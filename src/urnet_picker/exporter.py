"""Read models, verdict analysis, Clash YAML export and Markdown report."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from . import __version__
from .criteria import criteria_checklist, dump_criteria, normalize_criteria, summarize
from .paths import atomic_write, now_iso
from .store import Store
from .util import REGION_NAMES_ZH, country_label

GROUP_NAME = "urnet-picker"


def _hhmm(ts: Optional[str]) -> str:
    if not ts:
        return ""
    try:
        return ts.split("T")[1][:5]
    except Exception:
        return ts[-8:-3] if len(ts) >= 8 else ts


def analyze_nodes(nodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    measured = [n for n in nodes if n.get("latest") and n["latest"].get("alive") is True]
    dead = [n for n in nodes if n.get("latest") and n["latest"].get("alive") is False]
    danger = [n for n in nodes if n.get("latest") and n["latest"].get("alive") is False]
    if not nodes:
        return {"level": "info", "title": "还没有现役节点", "text": "导入密钥并扫描后，在这里锁定第一条节点；也可以先 `urnet web --demo` 看演示数据。"}
    if not measured and not dead:
        return {"level": "info", "title": "尚无复测数据", "text": "点「复测全部节点」用当前凭据测一轮速度（不会重建会话）。"}
    if dead:
        names = "、".join(str(n.get("name")) for n in dead)
        tail = "；其余节点正常。" if measured else "。"
        if measured:
            ratios = [n["ratio"] for n in measured if isinstance(n.get("ratio"), (int, float))]
            ks = [n for n in measured if str(n.get("country") or "").upper() == "HK" and isinstance(n.get("ratio"), (int, float))]
            extra = ""
            if ks and ks[0]["ratio"] > 1.1:
                extra = f"香港节点逆势 {ks[0]['ratio_pct']}%，晚高峰走港线更稳。"
            return {"level": "danger", "title": f"{len(dead)} 条节点掉线", "text": f"掉线：{names}。{extra}其余 {len(measured)} 条存活{tail}可在候选榜选合格备选换锁，或点「筛选新节点」。"}
        return {"level": "danger", "title": "全部节点掉线", "text": f"{names} 已不可达。立刻用候选榜备选换锁，或重新扫描。"}

    us = [n for n in measured if str(n.get("country") or "").upper() == "US" and isinstance(n.get("ratio"), (int, float))]
    hk = [n for n in measured if str(n.get("country") or "").upper() == "HK" and isinstance(n.get("ratio"), (int, float))]
    others = [n for n in measured if n not in us and n not in hk and isinstance(n.get("ratio"), (int, float))]
    latest_ts = max((n["latest"].get("taken_at") or "") for n in measured)
    stamp = _hhmm(latest_ts)
    prefix = f"{stamp} 复测结论　" if stamp else ""
    if len(us) >= 2:
        rs = [x["ratio"] for x in us]
        lo, hi = int(round(min(rs) * 100)), int(round(max(rs) * 100))
        spread = max(rs) - min(rs)
        if all(r < 0.85 for r in rs) and spread <= 0.3:
            hk_note = ""
            if hk and hk[0]["ratio"] > 1.1:
                speed = hk[0].get("current_mbps")
                hk_note = f"；香港 {hk[0]['ratio_pct']}%{'（' + format(speed, '.2f') + ' Mbps）' if speed else ''}，逆势上涨"
            return {
                "level": "warning",
                "title": f"{prefix}判定：出口拥堵，节点正常",
                "text": f"美国 {len(us)} 条节点当前速度为基线的 {lo}–{hi}%，且同步回落（降幅 {100 - hi}–{100 - lo}%）→ 晚高峰出口拥堵，节点本身正常，建议观察，暂不换锁{hk_note}。",
            }
    if others:
        pass
    rs = [n["ratio"] for n in measured if isinstance(n.get("ratio"), (int, float))]
    if rs:
        lo, hi = int(round(min(rs) * 100)), int(round(max(rs) * 100))
        label = "正常" if min(rs) >= 0.85 else "已有回落"
        return {"level": "ok" if min(rs) >= 0.85 else "info", "title": f"{prefix}{label}",
                "text": f"{len(measured)} 条节点存活，当前速度为基线的 {lo}–{hi}%。"}
    return {"level": "info", "title": "复测完成", "text": f"{len(measured)} 条节点存活。"}


def node_view(node: Dict[str, Any], latest: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    baseline = node.get("baseline_mbps") if isinstance(node.get("baseline_mbps"), (int, float)) else None
    status = node.get("status") or "unknown"
    alive: Optional[bool] = None
    current = None
    ratio = None
    if latest:
        alive = latest.get("alive")
        if alive:
            status = "active"
            current = latest.get("speed_mbps") if isinstance(latest.get("speed_mbps"), (int, float)) else None
            if current is not None and baseline:
                ratio = round(current / baseline, 3)
        elif alive is False:
            status = "dead"
    if status == "active" and alive is None:
        status = "unknown"
    return {
        "id": node.get("id"), "account": node.get("account"), "account_label": node.get("account_label"),
        "name": node.get("name"), "target": node.get("target"), "provider_cid": node.get("provider_cid"),
        "exit_ip": node.get("exit_ip"), "city": node.get("city"), "region": node.get("region"),
        "region_label": REGION_NAMES_ZH.get((node.get("region") or "").lower(), node.get("region")),
        "country": (node.get("country") or "").upper(), "country_label": country_label(node.get("country") or ""),
        "org": node.get("org"), "asn": node.get("asn"), "isp_class": node.get("isp_class") or "unknown",
        "locked_at": node.get("locked_at"), "baseline_mbps": baseline, "baseline_note": node.get("baseline_note"),
        "baseline_at": node.get("baseline_at"), "status": status, "alive": alive, "notes": node.get("notes"),
        "current_mbps": current, "ratio": ratio, "ratio_pct": int(round(ratio * 100)) if ratio is not None else None,
        "latency_ms": latest.get("latency_ms") if latest else None,
        "latest": latest,
    }


def load_criteria_or_default(store: Store) -> Dict[str, Any]:
    row = store.get_criteria("default")
    if row:
        try:
            return normalize_criteria(yaml.safe_load(row["content"]) or {})
        except Exception:
            pass
    return normalize_criteria({})


def build_overview(store: Store, vault: Any = None, criteria: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    criteria = criteria or load_criteria_or_default(store)
    nodes_raw = store.list_nodes()
    nodes = []
    for n in nodes_raw:
        latest = store.latest_measurement(n["id"])
        nodes.append(node_view(n, latest))
    nodes.sort(key=lambda n: (n.get("baseline_mbps") is None, -(n.get("baseline_mbps") or 0)))

    lock_cids = {n.get("provider_cid") for n in nodes_raw if n.get("provider_cid")}
    all_q = store.list_sweeps(qualified=True, limit=1000)
    backups = []
    seen = set()
    for s in all_q:
        cid = s.get("provider_cid")
        if not cid or cid in lock_cids or cid in seen:
            continue
        seen.add(cid)
        backups.append(s)

    accounts_raw = store.list_accounts()
    by_name = {a["name"]: a for a in accounts_raw}
    key_info = {k["name"]: k for k in (vault.masked() if vault else [])}
    accounts = []
    for name in sorted(set(by_name) | set(key_info)):
        a = by_name.get(name) or {"name": name}
        k = key_info.get(name) or {}
        accounts.append({
            "name": name, "label": a.get("label") or name, "has_key": bool(k),
            "masked_key": k.get("masked") or "—", "key_added_at": k.get("added_at"),
            "last_scan_at": a.get("last_scan_at"),
            "node_name": a.get("node_name"), "node_ip": a.get("node_ip"), "node_status": a.get("node_status"),
        })

    events = store.list_events(limit=20)
    c_row = store.get_criteria("default")
    payload = {
        "generated_at": now_iso(),
        "version": __version__,
        "demo": store.meta_get("demo") == "1",
        "stats": {
            "nodes_total": len(nodes),
            "nodes_alive": sum(1 for n in nodes if n["status"] == "active"),
            "nodes_dead": sum(1 for n in nodes if n["status"] == "dead"),
            "nodes_unknown": sum(1 for n in nodes if n["status"] == "unknown"),
            "qualified_backups": len(backups),
            "today_swaps": store.today_event_count(("lock", "swap")),
            "stage_counts": store.stage_counts(),
        },
        "verdict": analyze_nodes(nodes),
        "nodes": nodes,
        "events": events,
        "accounts": accounts,
        "criteria": {
            "summary": summarize(criteria),
            "checklist": criteria_checklist(criteria),
            "yaml": dump_criteria(criteria),
            "updated_at": c_row.get("updated_at") if c_row else None,
        },
        "qualified_backups": backups[:50],
    }
    return payload


def clash_config(nodes: List[Dict[str, Any]], group_name: str = GROUP_NAME) -> Dict[str, Any]:
    usable = [n for n in nodes if n.get("server") and n.get("port") and n.get("status") != "dead"]
    proxies = []
    seen = set()
    for n in usable:
        name = str(n.get("name") or "").strip() or f"node-{n.get('id')}"
        if name in seen:
            name = f"{name}-{n.get('id')}"
        seen.add(name)
        proxies.append({
            "name": name,
            "type": "http",
            "server": str(n["server"]),
            "port": int(n["port"]),
            "tls": True,
        })
    names = [p["name"] for p in proxies]
    return {
        "proxies": proxies,
        "proxy-groups": [{"name": group_name, "type": "select", "proxies": names + ["DIRECT"]}],
        "rules": [f"MATCH,{group_name}"],
    }


def clash_yaml(store: Store, group_name: str = GROUP_NAME) -> Dict[str, Any]:
    nodes = store.list_nodes()
    cfg = clash_config(nodes, group_name)
    body = yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False)
    header = (
        "# urnet-picker 生成的 Clash / FlClash 配置\n"
        f"# 生成时间: {now_iso()}\n"
        f"# 节点数: {len(cfg['proxies'])} · 按锁定基线速度降序\n"
        "# 注意: server 字段包含会话凭据，等同于一条临时代理账号，请勿外传或提交到仓库。\n"
        "# 节点会话掉线后凭据即失效：用 `urnet swap` 换锁或 `urnet lock` 重新锁定后重新导出。\n"
    )
    return {"yaml": header + body, "config": cfg, "nodes": nodes}


def export_clash(store: Store, path: Optional[Path] = None, add_event: bool = True) -> Dict[str, Any]:
    out = Path(path) if path else (store.home / "best_flclash.yaml")
    out.parent.mkdir(parents=True, exist_ok=True)
    built = clash_yaml(store)
    if not built["config"]["proxies"]:
        raise RuntimeError("没有可导出的现役节点（或全部已标记掉线），未写入配置。")
    backup = None
    if out.exists():
        import time

        backup = store.home / "backups" / f"{out.stem}_{time.strftime('%Y%m%d_%H%M%S')}{out.suffix}"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out, backup)
    atomic_write(out, built["yaml"])
    # self-check: parse back and verify structure
    parsed = yaml.safe_load(out.read_text(encoding="utf-8"))
    names = [p["name"] for p in parsed["proxies"]]
    assert len(names) == len(set(names)) == len(built["config"]["proxies"]), "节点名称重复"
    assert "DIRECT" in parsed["proxy-groups"][0]["proxies"], "proxy-group 缺少 DIRECT"
    assert parsed["rules"] and str(parsed["rules"][0]).startswith("MATCH,"), "rules 需以 MATCH 结束"
    if add_event:
        store.add_event("export", f"导出 Clash 配置（{len(names)} 节点）", f"{out.name} · 备份 {backup.name if backup else '无'}")
    return {"path": str(out), "backup": str(backup) if backup else None, "names": names, "count": len(names)}


def markdown_report(store: Store, criteria: Optional[Dict[str, Any]] = None) -> str:
    criteria = criteria or load_criteria_or_default(store)
    nodes = []
    for n in store.list_nodes():
        nodes.append(node_view(n, store.latest_measurement(n["id"])))
    nodes.sort(key=lambda n: (n.get("current_mbps") is None, -(n.get("current_mbps") or 0)))
    verdict = analyze_nodes(nodes)
    lines = [
        "# urnet-picker 节点报告",
        "",
        f"- 生成时间：{now_iso()}",
        f"- 条件：{criteria['name']}（{summarize(criteria)['preset_label']}）· 目标 {summarize(criteria)['target_text']}",
        f"- 结论：**{verdict['title']}** — {verdict['text']}",
        "",
        "## 现役节点",
        "",
        "| 节点 | 出口 IP | 地区 | 运营商 | IPPure | Scamalytics | 黑名单 | 当前速度 | 基线 | 较基线 | 延迟 | 状态 | 最近复测 |",
        "|---|---|---|---|---:|---:|---|---:|---:|---:|---:|---|---|",
    ]
    # pull score / blacklist summary from qualified sweeps by cid
    by_cid: Dict[str, Dict[str, Any]] = {}
    for s in store.list_sweeps(qualified=True, limit=1000):
        if s.get("provider_cid") and s["provider_cid"] not in by_cid:
            by_cid[s["provider_cid"]] = s
    for n in nodes:
        s = by_cid.get(n.get("provider_cid") or "", {})
        score = s.get("ippure_score")
        scam = s.get("scamalytics")
        bl = s.get("blacklist") or {}
        if bl:
            bl_summary = " / ".join(f"{k}:{'未知' if v == 'unknown' else ('命中' if v == 'hit' else '净')}" for k, v in bl.items())
        else:
            bl_summary = "—"
        region_parts = [country_label(n["country"])]
        for part in (n.get("region_label") or n.get("region") or "", n.get("city") or ""):
            part = (part or "").strip()
            if not part or part.lower() in {p.lower() for p in region_parts}:
                continue
            if str(n.get("country") or "").upper() == "HK" and part.lower() in ("hong kong", "hongkong"):
                continue
            region_parts.append(part)
        region = " ".join(region_parts)
        lines.append("| {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} | {} |".format(
            n.get("name") or "—", n.get("exit_ip") or "—", region or "—", n.get("org") or "—",
            score if score is not None else "—", scam if scam is not None else "—", bl_summary,
            f"{n['current_mbps']:.2f} Mbps" if isinstance(n.get("current_mbps"), (int, float)) else "未知",
            f"{n['baseline_mbps']:.2f}" if isinstance(n.get("baseline_mbps"), (int, float)) else "—",
            f"{n['ratio_pct']}%" if n.get("ratio_pct") is not None else "—",
            f"{n['latency_ms']:.0f} ms" if isinstance(n.get("latency_ms"), (int, float)) else "—",
            {"active": "存活", "dead": "掉线"}.get(n.get("status"), "待复测"),
            _hhmm(n["latest"].get("taken_at")) if n.get("latest") else "—",
        ))
    lines += ["", "## 说明", "", "- 「当前速度」为最近一次复测中位值（5 MB × 3 次）；基线为锁定时或早间记录。",
              "- 同一时段比较才有意义：全网同步下降多为出口拥堵，不代表节点变差。",
              "- 未知一律标注为未知，未做推测。",
              "- 凭据只保存在本机状态库与导出的 YAML 中，本报告不含凭据。", ""]
    return "\n".join(lines)
