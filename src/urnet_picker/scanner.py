"""High-level operations: build pool, scan candidates, lock/swap a session, retest nodes.

Invariants enforced here (see docs/PITFALLS.md):
  * Every URnetwork API call goes direct (never through local proxy env).
  * Free tier = one active session per account: any create replaces the old one.
  * A live locked node is never sacrificed without explicit force/confirmation.
  * Credentials written to config must come from the *latest* successful session.
  * Measurements that cannot be obtained are stored as unknown, never guessed.
"""
from __future__ import annotations

import random
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

from . import gates, probes
from .api import ApiError, ProxyInfo, URClient
from .criteria import target_id
from .paths import NumberedLock, log, now_iso
from .store import Store
from .util import country_label, region_label


# ---------------------------------------------------------------------------
# errors (carry data for CLI/JSON/API)
# ---------------------------------------------------------------------------
class ScanError(RuntimeError):
    code = "scan_error"

    def __init__(self, message: str, **data: Any):
        super().__init__(message)
        self.data = data


class AccountLockedError(ScanError):
    code = "account_locked"


class NeedConfirmError(ScanError):
    code = "need_confirm"


class CandidateNotFoundError(ScanError):
    code = "candidate_not_found"


class LockFailedError(ScanError):
    code = "lock_failed"


class SwapError(ScanError):
    code = "swap_failed"


@dataclass
class StoredProxy:
    """Credentials reconstructed from a locked node for retesting (no API calls)."""

    server: str
    port: int

    @property
    def proxy_url(self) -> str:
        return f"https://{self.server}:{self.port}"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _provider_rank(tier: Any) -> int:
    try:
        t = int(tier)
    except Exception:
        return 2
    return 0 if t == 3 else (1 if t == 2 else 2)


def order_for_scan(items: List[Dict[str, Any]], order: str = "resfirst", seed: int = 7) -> List[Dict[str, Any]]:
    """Queue ordering. resfirst: tier-3 + low estimated bandwidth first (more likely home lines)."""
    rows = list(items)
    if order == "rand":
        random.Random(seed).shuffle(rows)
        return rows
    if order == "bpsasc":
        rows.sort(key=lambda c: (c.get("estimated_bps") is None, c.get("estimated_bps") or 0))
        return rows
    if order == "bpsdesc":
        rows.sort(key=lambda c: -(c.get("estimated_bps") or 0))
        return rows
    rnd = random.Random(seed)
    jitter = {id(c): rnd.random() for c in rows}

    def key(c: Dict[str, Any]):
        bps = c.get("estimated_bps") or 0
        band = 0 if bps <= 3_000_000 else 1
        return (_provider_rank(c.get("tier")), band, jitter[id(c)])

    rows.sort(key=key)
    return rows


def default_node_name(cc: str, region: str, city: str, ip: str, existing: Iterable[str] = ()) -> str:
    cc = (cc or "XX").upper()
    r = region_label(region)
    c = (city or "").strip()
    if c and r and gates.norm_region(c) != gates.norm_region(r) and cc != "HK":
        base = f"{cc}-{r}-{c}"
    elif c:
        base = f"{cc}-{c}"
    elif r:
        base = f"{cc}-{r}"
    else:
        base = f"{cc}-node"
    base = base.replace(" ", "")
    taken = set(existing)
    if base not in taken:
        return base
    tail = (ip or "").split(".")[-1]
    cand = f"{base}-{tail}"
    n = 2
    while cand in taken:
        cand = f"{base}-{tail}-{n}"
        n += 1
    return cand


def _blank_record(cid: str, est_bps: Any, tier: Any) -> Dict[str, Any]:
    return {
        "provider_cid": cid,
        "est_bps": est_bps,
        "tier": tier,
        "stage": "create",
        "reasons": [],
        "exit_ip": None,
        "city": None,
        "region": None,
        "country": None,
        "org": None,
        "asn": None,
        "isp_class": None,
        "ippure_score": None,
        "residential": None,
        "scamalytics": None,
        "blacklist": {},
        "speed_median": None,
        "latency_median": None,
        "measured_at": now_iso(),
        "payload": {},
    }


def _enrich(rec: Dict[str, Any], evidence: Dict[str, Any], verdict: Dict[str, Any]) -> Dict[str, Any]:
    ipp = evidence.get("ippure") or {}
    ipi = evidence.get("ipinfo") or {}
    rec["stage"] = verdict.get("stage")
    rec["reasons"] = list(verdict.get("reasons") or [])
    rec["exit_ip"] = verdict.get("exit_ip") or evidence.get("exit_ip") or (evidence.get("ip_checks") or [""])[0] or None
    rec["city"] = ipp.get("city") or ipi.get("city") or None
    rec["region"] = ipp.get("state") or ipi.get("region") or None
    rec["country"] = (ipp.get("country_code") or ipi.get("country") or None)
    org = ipp.get("as_organization") or ipi.get("org") or ""
    rec["org"] = org or None
    rec["asn"] = ipp.get("asn_number")
    rec["isp_class"] = gates.classify_isp(org, rec["asn"], rec["exit_ip"] or "")
    rec["ippure_score"] = ipp.get("score") if isinstance(ipp.get("score"), (int, float)) else None
    rec["residential"] = bool(ipp.get("residential")) if ipp else None
    scam = (evidence.get("scamalytics") or {}).get("score")
    rec["scamalytics"] = int(scam) if isinstance(scam, (int, float)) else None
    bl = evidence.get("blacklists") or {}
    rec["blacklist"] = {name: (v or {}).get("status", "unknown") for name, v in bl.items()}
    sp = evidence.get("speed") or {}
    rec["speed_median"] = sp.get("median_mbps") if isinstance(sp.get("median_mbps"), (int, float)) else None
    lat = evidence.get("latency") or {}
    rec["latency_median"] = lat.get("median_ms") if isinstance(lat.get("median_ms"), (int, float)) else None
    rec["measured_at"] = now_iso()
    rec["payload"] = evidence
    rec["warnings"] = list(verdict.get("warnings") or [])
    rec["retryable"] = bool(verdict.get("retryable"))
    return rec


def probe_candidate(info: ProxyInfo, criteria: Dict[str, Any], checker: probes.BlacklistChecker,
                    home: Path, on_step: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Staged verification of one created session. Cheap gates first, speed last."""
    hard = criteria["hard"]
    geo = hard.get("geo_sources") or []
    evidence: Dict[str, Any] = {}

    def step(msg: str) -> None:
        if on_step:
            on_step(msg)

    step("IP")
    checks = int(hard.get("ip_checks") or 3)
    ips, ip_errors = probes.exit_ip_checks(info, checks)
    evidence["ip_checks"] = ips
    evidence["ip_errors"] = ip_errors
    v = gates.evaluate_gates(evidence, criteria)
    evidence["exit_ip"] = v.get("exit_ip")
    if v["stage"] == "gate_ip":
        return _enrich({}, evidence, v)
    exit_ip = evidence["exit_ip"]

    if "ippure" in geo:
        step("IPPure")
        raw = probes.ippure_raw(info, exit_ip)
        ipp = probes.extract_ippure(raw)
        evidence["ippure"] = ipp
        evidence["ippure_raw"] = raw
        v = gates.evaluate_gates(evidence, criteria)
        if v["stage"] == "gate_ippure":
            return _enrich({}, evidence, v)

    if "ipinfo" in geo:
        step("ipinfo")
        ipi = probes.ipinfo_lookup(info, exit_ip)
        evidence["ipinfo"] = ipi
        v = gates.evaluate_gates(evidence, criteria)
        if v["stage"] == "gate_ipinfo":
            return _enrich({}, evidence, v)

    step("黑名单")
    bl = checker.check_all(exit_ip, hard.get("blocklists") or [])
    evidence["blacklists"] = bl
    v = gates.evaluate_gates(evidence, criteria)
    if v["stage"] == "gate_blacklist":
        return _enrich({}, evidence, v)

    step("Scamalytics")
    evidence["scamalytics"] = probes.scamalytics_score(exit_ip, info)

    step("测速")
    with NumberedLock(home, "speed"):
        evidence["latency"] = probes.latency_ms(info, int(hard.get("latency_runs") or 5))
        evidence["speed"] = probes.speed_median(info, int(hard.get("speed_runs") or 3), int(hard.get("speed_bytes") or 5_000_000))
    verdict = gates.evaluate_gates(evidence, criteria)
    return _enrich({}, evidence, verdict)


# ---------------------------------------------------------------------------
# pool building
# ---------------------------------------------------------------------------
_COUNTRY_QUERY = {
    "US": "United States",
    "DE": "Germany",
    "HK": "Hong Kong",
    "GB": "United Kingdom",
    "JP": "Japan",
    "SG": "Singapore",
    "CA": "Canada",
    "AU": "Australia",
    "FR": "France",
    "NL": "Netherlands",
}


def build_pool(store: Store, client: URClient, criteria: Dict[str, Any], target: Optional[str] = None,
               max_locations: int = 10, max_pool: int = 300, rounds: int = 2,
               on_progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Discover locations and accumulate provider candidates into the store."""
    target = target or target_id(criteria)
    cfg = criteria["target"]
    cc = cfg["country"]
    state = cfg.get("state")
    emit = on_progress or log

    terms: List[str] = []
    base_q = _COUNTRY_QUERY.get(cc, cc)
    if state and state.lower() != base_q.lower():
        terms.append(state)
    terms.append(base_q)
    for q in criteria.get("pool_queries") or []:
        if q not in terms:
            terms.append(q)

    locs: Dict[str, Dict[str, Any]] = {}
    for term in terms:
        try:
            found = client.find_provider_locations(term)
        except Exception as exc:
            emit(f"地点查询失败 {term!r}: {exc}")
            continue
        for l in found:
            if str(l.get("country_code") or "").upper() != cc:
                continue
            if state and gates.norm_region(l.get("region") or "") != gates.norm_region(state):
                continue
            if l.get("location_type") not in ("city", "region", "country", None, ""):
                continue
            lid = l.get("location_id")
            if lid and lid not in locs:
                locs[lid] = l
        time.sleep(0.08)
    ranked = sorted(locs.values(), key=lambda x: -(x.get("provider_count") or 0))[:max_locations]
    emit(f"发现地点 {len(locs)} 个，取前 {len(ranked)} 个建池")
    if not ranked:
        return {"target": target, "locations": 0, "pool_added": 0, "pool_total": store.pool_count(target)}

    start_total = store.pool_count(target)
    for rnd in range(max(1, rounds)):
        for l in ranked:
            if store.pool_count(target) >= max_pool:
                break
            for mode in ("quality", "speed"):
                try:
                    providers = client.find_providers([l["location_id"]], count=40, rank_mode=mode)
                except Exception:
                    continue
                store.add_pool_items(target, providers, source=f"{l.get('name')}/{mode}")
                time.sleep(0.08)
        emit(f"建池第 {rnd + 1} 轮：池内 {store.pool_count(target)} 条")
        if store.pool_count(target) >= max_pool:
            break

    # multi-location slices often reveal providers single specs do not
    ids = [l["location_id"] for l in ranked]
    rng = random.Random(4)
    if len(ids) >= 2 and store.pool_count(target) < max_pool:
        for _ in range(2):
            shuffled = list(ids)
            rng.shuffle(shuffled)
            for i in range(0, len(shuffled), 6):
                group = shuffled[i:i + 6]
                mode = rng.choice(["quality", "speed"])
                try:
                    providers = client.find_providers(group, count=60, rank_mode=mode)
                except Exception:
                    continue
                store.add_pool_items(target, providers, source=f"multi/{mode}")
                time.sleep(0.08)
                if store.pool_count(target) >= max_pool:
                    break
    total = store.pool_count(target)
    emit(f"建池完成：{start_total} → {total} 条")
    return {"target": target, "locations": len(ranked), "pool_added": total - start_total, "pool_total": total}


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------
def _target_value(criteria: Dict[str, Any]) -> str:
    return target_id(criteria)


def scan(store: Store, vault: Any, criteria: Dict[str, Any], account: str,
         budget: int = 50, stop_after: Optional[int] = None, order: str = "resfirst",
         force: bool = False, build_if_empty: bool = True,
         on_progress: Optional[Callable[[Dict[str, Any]], None]] = None) -> Dict[str, Any]:
    key = vault.get(account)
    if not key:
        raise ScanError(f"账号 {account} 还没有密钥。先运行 `urnet keys import` 或 `urnet keys add {account} <key>`。")
    store.upsert_account(account)
    target = _target_value(criteria)
    current = store.get_node(account)
    sacrificed = None
    if current and current.get("status") != "dead":
        if not force:
            raise AccountLockedError(
                f"账号 {account} 正在使用节点 {current.get('name')}（{current.get('exit_ip')}）。"
                "继续扫描会建新会话并顶掉它；确认要牺牲它请加 --sacrifice。",
                account=account, node={k: current.get(k) for k in ("name", "exit_ip", "status")},
            )
        sacrificed = {k: current.get(k) for k in ("name", "exit_ip")}
        store.update_node(current["id"], status="dead")
        store.add_event("sacrifice", f"账号 {account} 牺牲现役节点 {current.get('name')}（{current.get('exit_ip')}）用于扫新节点", account=account)

    run_id = uuid.uuid4().hex[:10]
    client = URClient(key, account)
    checker = probes.BlacklistChecker(store.home)

    if build_if_empty and store.pool_count(target) == 0:
        build_pool(store, client, criteria, target, on_progress=lambda m: log(f"[{run_id}] {m}"))

    pool = store.untested_pool(target, account)
    queue = order_for_scan(pool, order=order)[: max(0, int(budget))]
    if not queue:
        client.clear_all()
        raise ScanError(f"目标 {target} 没有待测候选（池内共 {store.pool_count(target)} 条）。可先 `urnet pool build --preset ...` 扩池。")

    if stop_after is None:
        stop_after = criteria.get("count", 1) if criteria.get("strategy", "until_first") == "until_first" else 9999

    target_count = max(1, int(criteria.get("count") or 1))
    qualified_found = 0
    tested = 0
    last_was_qualified = False
    stop_reason = "budget"

    for idx, cand in enumerate(queue, 1):
        cid = cand["provider_cid"]
        rec = _blank_record(cid, cand.get("estimated_bps"), cand.get("tier"))
        try:
            info = client.create_provider(cid)
        except Exception as exc:
            rec["stage"] = "create_failed"
            rec["reasons"] = [f"create_failed: {type(exc).__name__}: {str(exc)[:120]}"]
            rec["measured_at"] = now_iso()
            store.add_sweep(run_id, account, target, rec)
            tested += 1
            last_was_qualified = False
            if on_progress:
                on_progress({"idx": idx, "total": len(queue), "record": rec, "qualified_found": qualified_found})
            log(f"[{run_id}] {idx}/{len(queue)} {cid} 建会话失败")
            continue

        try:
            probed = probe_candidate(info, criteria, checker, store.home)
            rec.update({k: v for k, v in probed.items() if k != "payload"})
            rec["payload"] = probed.get("payload") or {}
        except Exception as exc:
            rec["stage"] = "exception"
            rec["reasons"] = [f"probe_exception: {type(exc).__name__}: {str(exc)[:140]}"]
            rec["measured_at"] = now_iso()

        rec["measured_at"] = rec.get("measured_at") or now_iso()
        store.add_sweep(run_id, account, target, rec)
        tested += 1
        is_q = rec.get("stage") == "qualified"
        last_was_qualified = is_q
        if is_q:
            qualified_found += 1
            log(f"[{run_id}] PASS {qualified_found} ip={rec.get('exit_ip')} {rec.get('city')} {rec.get('org')} "
                f"score={rec.get('ippure_score')} speed={rec.get('speed_median')}M")
        else:
            log(f"[{run_id}] {idx}/{len(queue)} {cid} {rec.get('stage')} {rec.get('reasons')}")
        if on_progress:
            on_progress({"idx": idx, "total": len(queue), "record": rec, "qualified_found": qualified_found})

        if criteria.get("strategy") == "until_first":
            if qualified_found >= max(1, int(stop_after or 1)) or qualified_found >= target_count:
                stop_reason = "qualified"
                break
        time.sleep(0.3)

    # Only the very last created session can still be alive. Keep it if it
    # passed; otherwise clear it so the account is not left holding a dud.
    session_kept = bool(last_was_qualified)
    if not session_kept:
        try:
            client.clear_all()
        except Exception as exc:
            log(f"[{run_id}] 清理末次会话失败: {exc}")

    store.touch_scan(account)
    summary = {
        "run_id": run_id, "account": account, "target": target, "tested": tested, "qualified": qualified_found,
        "session_kept": session_kept, "stop_reason": stop_reason, "sacrificed": sacrificed,
    }
    title = f"账号 {account} 扫描 {country_label(criteria['target']['country'])}：试 {tested} · 合格 {qualified_found}"
    detail = f"目标 {target} · 停止原因 {stop_reason} · 末次会话{'保留（可锁定）' if session_kept else '已清理'}"
    store.add_event("scan", title, detail, account)
    return summary


# ---------------------------------------------------------------------------
# lock / swap
# ---------------------------------------------------------------------------
def _find_candidate(store: Store, target: str, ref: str) -> Dict[str, Any]:
    rows = store.list_sweeps(target=target, qualified=True, limit=1000)
    ref = (ref or "").strip()
    for r in rows:
        if r.get("provider_cid") == ref or r.get("exit_ip") == ref:
            return r
    raise CandidateNotFoundError(
        f"在 {target} 的合格候选里找不到 {ref!r}。先看 `urnet candidates --target {target}`。",
        ref=ref, target=target,
    )


def lock(store: Store, vault: Any, criteria: Dict[str, Any], account: str, ref: str,
         force: bool = False, verify: bool = True,
         on_progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Rebuild a session for a qualified candidate, re-verify, keep it and persist node."""
    key = vault.get(account)
    if not key:
        raise ScanError(f"账号 {account} 还没有密钥。")
    store.upsert_account(account)
    target = _target_value(criteria)
    cand = _find_candidate(store, target, ref)
    current = store.get_node(account)
    if current and current.get("status") != "dead" and not force:
        raise NeedConfirmError(
            f"锁定新节点会顶掉账号 {account} 当前节点 {current.get('name')}（{current.get('exit_ip')}）。确认请加 --yes。",
            account=account, current={k: current.get(k) for k in ("name", "exit_ip", "status")}, candidate=cand.get("exit_ip"),
        )

    old = {k: current.get(k) for k in ("name", "exit_ip", "id")} if current else None
    if current and current.get("status") != "dead":
        store.update_node(current["id"], status="dead")

    client = URClient(key, account)
    run_id = "lock-" + uuid.uuid4().hex[:8]
    try:
        info = client.create_provider(cand["provider_cid"])
    except Exception as exc:
        store.update_node(current["id"], status="dead") if current else None
        store.add_event("lock_failed", f"账号 {account} 锁定 {cand.get('exit_ip')} 失败：无法建立会话", str(exc)[:200], account)
        raise LockFailedError(f"无法为候选 {cand.get('exit_ip')} 建立会话：{exc}", candidate_ip=cand.get("exit_ip"))

    rec = _blank_record(cand["provider_cid"], cand.get("est_bps"), cand.get("tier"))
    checker = probes.BlacklistChecker(store.home)
    if verify:
        try:
            probed = probe_candidate(info, criteria, checker, store.home, on_step=on_progress)
        except Exception as exc:
            probed = {"stage": "exception", "reasons": [f"probe_exception: {type(exc).__name__}: {str(exc)[:140]}"], "exit_ip": cand.get("exit_ip"), "payload": {}}
        rec.update({k: v for k, v in probed.items() if k != "payload"})
        rec["payload"] = probed.get("payload") or {}
        store.add_sweep(run_id, account, target, rec)
        if rec.get("stage") != "qualified":
            try:
                client.clear_all()
            except Exception:
                pass
            store.add_event("lock_failed", f"账号 {account} 候选 {cand.get('exit_ip')} 复验未过：{rec.get('stage')}", str(rec.get("reasons"))[:240], account)
            raise LockFailedError(
                f"候选 {cand.get('exit_ip')} 复验未通过（{rec.get('stage')}）：{', '.join(rec.get('reasons') or [])}。会话已清理，未改动节点。",
                reasons=rec.get("reasons") or [], stage=rec.get("stage"), candidate_ip=cand.get("exit_ip"),
            )
    else:
        rec = dict(cand)
        rec["payload"] = {}

    exit_ip = rec.get("exit_ip") or cand.get("exit_ip")
    cc = (rec.get("country") or cand.get("country") or criteria["target"]["country"] or "").upper()
    org = rec.get("org") or cand.get("org") or ""
    city = rec.get("city") or cand.get("city") or ""
    region = rec.get("region") or cand.get("region") or ""
    existing_names = [n.get("name") for n in store.list_nodes() if n.get("account") != account]
    name = default_node_name(cc, region, city, exit_ip or "", existing_names)
    speed = rec.get("speed_median") if isinstance(rec.get("speed_median"), (int, float)) else (cand.get("speed_median") if isinstance(cand.get("speed_median"), (int, float)) else None)
    latency = rec.get("latency_median") if isinstance(rec.get("latency_median"), (int, float)) else None
    node_data = {
        "name": name, "target": target, "provider_cid": cand["provider_cid"], "exit_ip": exit_ip,
        "city": city, "region": region, "country": cc, "org": org,
        "asn": rec.get("asn") or cand.get("asn"), "isp_class": rec.get("isp_class") or cand.get("isp_class") or gates.classify_isp(org, None, exit_ip or ""),
        "server": info.server, "port": info.https_proxy_port,
        "locked_at": now_iso(), "baseline_mbps": speed, "baseline_note": "锁定时测速", "baseline_at": now_iso(),
        "status": "active", "notes": "",
    }
    node_id = store.save_node(account, node_data)
    ev_payload = (rec.get("payload") or {}).get("speed") or {}
    samples = ev_payload.get("runs") or []
    speed_runs = [r.get("mbps") for r in samples if isinstance(r, dict) and isinstance(r.get("mbps"), (int, float))]
    lat = (rec.get("payload") or {}).get("latency") or {}
    store.add_measurement(
        node_id, account, exit_ip, "lock", speed, speed_runs, latency, lat.get("values_ms") or [], True,
        note=f"锁定复验 · IPP {rec.get('ippure_score')}",
    )
    kind = "swap" if old and old.get("exit_ip") else "lock"
    if old and old.get("exit_ip"):
        title = f"账号 {account} 换锁：{old.get('name')} → {name}（{exit_ip}）"
        detail = f"新节点 {speed} Mbps · IPP {rec.get('ippure_score')}"
    else:
        title = f"锁定 {name}（{exit_ip}）"
        detail = f"账号 {account} · {speed} Mbps · IPP {rec.get('ippure_score')}"
    store.add_event(kind, title, detail, account)
    node = store.get_node(account) or {}
    return {"node": node, "old": old, "candidate": cand, "record": rec}


def swap(store: Store, vault: Any, criteria: Dict[str, Any], account: str, force: bool = False,
         max_tries: int = 4, on_progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Replace the account's node using the qualified backup queue, best first."""
    key = vault.get(account)
    if not key:
        raise ScanError(f"账号 {account} 还没有密钥。")
    target = _target_value(criteria)
    current = store.get_node(account)
    if current and current.get("status") != "dead" and not force:
        raise NeedConfirmError(
            f"换锁会顶掉账号 {account} 当前节点 {current.get('name')}（{current.get('exit_ip')}）。确认请加 --yes。",
            account=account, current={k: current.get(k) for k in ("name", "exit_ip", "status")},
        )
    exclude_cids = {current.get("provider_cid")} if current else set()
    exclude_ips = {current.get("exit_ip")} if current else set()
    backups = store.qualified_backups(target, exclude_cids=exclude_cids, exclude_ips=exclude_ips,
                                      rank_by=criteria["prefer"].get("rank_by", "speed"), limit=max_tries)
    if not backups:
        raise SwapError(f"目标 {target} 没有合格备选可换。先扫描或检查候选榜。", target=target)
    attempts = []
    last_err: Optional[Exception] = None
    for i, cand in enumerate(backups):
        try:
            res = lock(store, vault, criteria, account, cand["provider_cid"], force=True, on_progress=on_progress)
            attempts.append({"cid": cand["provider_cid"], "ip": cand.get("exit_ip"), "ok": True})
            res["attempts"] = attempts
            return res
        except LockFailedError as exc:
            last_err = exc
            attempts.append({"cid": cand["provider_cid"], "ip": cand.get("exit_ip"), "ok": False, "error": str(exc)})
            continue
    raise SwapError("所有备选都未通过复验，账号当前无可用节点。", attempts=attempts, last_error=str(last_err) if last_err else None)


# ---------------------------------------------------------------------------
# retest (never touches session API)
# ---------------------------------------------------------------------------
def retest_nodes(store: Store, criteria: Dict[str, Any], node_ids: Optional[List[int]] = None,
                 kind: str = "retest", add_event: bool = True) -> List[Dict[str, Any]]:
    nodes = store.list_nodes()
    if node_ids is not None:
        nodes = [n for n in nodes if n["id"] in set(node_ids)]
    hard = criteria["hard"]
    checks = int(hard.get("ip_checks") or 3)
    results: List[Dict[str, Any]] = []
    for n in nodes:
        if not n.get("server") or not n.get("port"):
            results.append({"node": n, "alive": None, "error": "missing credentials", "speed_mbps": None, "latency_ms": None})
            continue
        proxy = StoredProxy(server=str(n["server"]), port=int(n["port"]))
        ips, errs = probes.exit_ip_checks(proxy, checks)
        alive_ips = [x for x in ips if x]
        alive = bool(alive_ips)
        speed = None
        lat_vals: List[float] = []
        speed_runs: List[Optional[float]] = []
        note = ""
        if alive:
            if n.get("exit_ip") and alive_ips[0] != n.get("exit_ip"):
                note = f"出口 IP 变为 {alive_ips[0]}"
            with NumberedLock(store.home, "speed"):
                lat = probes.latency_ms(proxy, int(hard.get("latency_runs") or 5))
                lat_vals = lat.get("values_ms") or []
                lat_med = lat.get("median_ms")
                sp = probes.speed_median(proxy, int(hard.get("speed_runs") or 3), int(hard.get("speed_bytes") or 5_000_000))
            runs = sp.get("runs") or []
            speed_runs = [r.get("mbps") for r in runs if isinstance(r, dict)]
            speed = sp.get("median_mbps") if isinstance(sp.get("median_mbps"), (int, float)) else None
        else:
            lat_med = None
            note = "出口不可达"
        store.add_measurement(n["id"], n.get("account"), alive_ips[0] if alive_ips else n.get("exit_ip"), kind,
                              speed, speed_runs, lat_med, lat_vals, alive, note)
        new_status = "active" if alive else "dead"
        if n.get("status") != new_status:
            store.update_node(n["id"], status=new_status)
        baseline = n.get("baseline_mbps")
        ratio = round(speed / baseline, 3) if isinstance(speed, (int, float)) and isinstance(baseline, (int, float)) and baseline > 0 else None
        results.append({
            "node": n, "node_id": n["id"], "name": n.get("name"), "exit_ip": alive_ips[0] if alive_ips else n.get("exit_ip"),
            "alive": alive, "speed_mbps": speed, "speed_runs": speed_runs, "latency_ms": lat_med, "latency_samples": lat_vals,
            "ratio": ratio, "baseline_mbps": baseline, "note": note,
        })
        time.sleep(0.2)

    if add_event and results:
        alive_n = sum(1 for r in results if r["alive"] is True)
        dead = [r for r in results if r["alive"] is False]
        if dead:
            title = f"复测：{alive_n}/{len(results)} 存活，{len(dead)} 条掉线"
            detail = "掉线：" + "、".join(f"{r.get('name')}" for r in dead)
            store.add_event("alert", title, detail)
        else:
            ratios = [r["ratio"] for r in results if isinstance(r.get("ratio"), (int, float))]
            span = f" · 较基线 {int(min(ratios) * 100)}–{int(max(ratios) * 100)}%" if ratios else ""
            store.add_event("retest", f"全量复测：{alive_n}/{len(results)} 存活{span}",
                            "；".join(f"{r.get('name')} {r.get('speed_mbps')} Mbps" for r in results if r.get("speed_mbps") is not None))
    return results
