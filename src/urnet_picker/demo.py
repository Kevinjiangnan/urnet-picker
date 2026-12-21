"""Seed a realistic, fully local demo database (no network, fake keys, fake cids)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .criteria import dump_criteria, normalize_criteria
from .keys import KeyVault
from .store import Store

DEMO_DAY = "2026-12-21"


def _ts(hhmm: str) -> str:
    return f"{DEMO_DAY}T{hhmm}:00+08:00"


def _fake_key(letter: str) -> str:
    return f"urn_DEMO{letter}0000000000000000000000000000000000000000000000000000"


NODES: List[Dict[str, Any]] = [
    {
        "account": "acctB", "label": "账号B", "name": "US-德克萨斯-Pharr", "provider_cid": "demo-cid-pharr",
        "exit_ip": "198.51.100.17", "city": "Pharr", "region": "Texas", "country": "US", "org": "RCN",
        "isp_class": "infra", "baseline_mbps": 10.53, "baseline_note": "早间基线", "baseline_at": _ts("08:20"),
        "locked_at": _ts("13:40"), "server": "demo-pharr.edge.invalid", "port": 443,
        "current": 2.60, "samples": [2.55, 2.60, 2.64], "latency": 590, "measured_at": _ts("20:29"),
        "ippure_score": 1, "scamalytics": 14, "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "unknown"},
    },
    {
        "account": "acctA", "label": "账号A", "name": "US-华盛顿-Seattle-87", "provider_cid": "demo-cid-sea87",
        "exit_ip": "198.51.100.87", "city": "Seattle", "region": "Washington", "country": "US", "org": "Atlas Networks",
        "isp_class": "infra", "baseline_mbps": 9.81, "baseline_note": "晨测（替补榜）", "baseline_at": _ts("08:10"),
        "locked_at": _ts("20:40"), "server": "demo-sea87.edge.invalid", "port": 443,
        "current": 2.51, "samples": [2.48, 2.51, 2.56], "latency": 612, "measured_at": _ts("20:40"),
        "ippure_score": 8, "scamalytics": 18, "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "unknown"},
    },
    {
        "account": "acctC", "label": "账号C", "name": "DE-勃兰登堡-Falkensee", "provider_cid": "demo-cid-ff",
        "exit_ip": "203.0.113.45", "city": "Falkensee", "region": "Brandenburg", "country": "DE", "org": "Versatel",
        "isp_class": "infra", "baseline_mbps": 8.67, "baseline_note": "早间基线", "baseline_at": _ts("08:15"),
        "locked_at": _ts("08:40"), "server": "demo-ff.edge.invalid", "port": 443,
        "current": 2.45, "samples": [2.40, 2.45, 2.50], "latency": 730, "measured_at": _ts("20:29"),
        "ippure_score": 6, "scamalytics": 22, "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "unknown"},
    },
    {
        "account": "acctD", "label": "账号D", "name": "US-华盛顿-Seattle-84", "provider_cid": "demo-cid-sea84",
        "exit_ip": "198.51.100.84", "city": "Seattle", "region": "Washington", "country": "US", "org": "Atlas Networks",
        "isp_class": "infra", "baseline_mbps": 8.47, "baseline_note": "早间基线", "baseline_at": _ts("08:12"),
        "locked_at": _ts("13:35"), "server": "demo-sea84.edge.invalid", "port": 443,
        "current": 2.63, "samples": [2.58, 2.63, 2.70], "latency": 640, "measured_at": _ts("20:29"),
        "ippure_score": 0, "scamalytics": 9, "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "unknown"},
    },
    {
        "account": "acctE", "label": "账号E", "name": "US-加州-ElSegundo", "provider_cid": "demo-cid-els",
        "exit_ip": "198.51.100.90", "city": "El Segundo", "region": "California", "country": "US", "org": "Charter Communications",
        "isp_class": "infra", "baseline_mbps": 7.73, "baseline_note": "早间基线", "baseline_at": _ts("08:22"),
        "locked_at": _ts("15:32"), "server": "demo-els.edge.invalid", "port": 443,
        "current": 2.06, "samples": [2.01, 2.06, 2.12], "latency": 664, "measured_at": _ts("20:29"),
        "ippure_score": 4, "scamalytics": 11, "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "unknown"},
    },
    {
        "account": "acctF", "label": "账号F", "name": "HK-香港-HongKong", "provider_cid": "demo-cid-hk",
        "exit_ip": "203.0.113.54", "city": "Hong Kong", "region": "Hong Kong", "country": "HK", "org": "HKBN",
        "isp_class": "infra", "baseline_mbps": 2.87, "baseline_note": "午后基准", "baseline_at": _ts("14:03"),
        "locked_at": _ts("14:03"), "server": "demo-hk.edge.invalid", "port": 443,
        "current": 4.23, "samples": [4.17, 4.23, 4.28], "latency": 410, "measured_at": _ts("20:29"),
        "ippure_score": 2, "scamalytics": 6, "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "unknown"},
    },
]

# 14 real 2026-12-21 HK backups (IPs/orgs/IPPure from that evening's backup sheet).
HK_BACKUPS = [
    ("192.0.2.101", "HKBN (Hong Kong Broadband)", 3, "infra", 2.51, "14:02"),
    ("192.0.2.102", "AS9269 Hong Kong Broadband Network Ltd.", 5, "infra", 7.17, "08:39"),
    ("192.0.2.103", "HKBN (Hong Kong Broadband)", 3, "infra", 2.08, "15:25"),
    ("192.0.2.104", "HGC Global Communications", 9, "personal", 8.50, "09:04"),
    ("192.0.2.105", "AS9304 HGC Global Communications Limited", None, "personal", 7.78, "08:41"),
    ("192.0.2.106", "AS9304 HGC Global Communications Limited", None, "personal", 6.86, "08:51"),
    ("192.0.2.107", "AS9304 HGC Global Communications Limited", None, "personal", 6.68, "08:48"),
    ("192.0.2.108", "AS9304 HGC Global Communications Limited", None, "personal", 6.65, "08:49"),
    ("192.0.2.109", "AS9304 HGC Global Communications Limited", None, "personal", 6.63, "08:48"),
    ("192.0.2.110", "AS9304 HGC Global Communications Limited", None, "personal", 6.37, "08:42"),
    ("192.0.2.111", "AS9304 HGC Global Communications Limited", None, "personal", 6.20, "08:34"),
    ("192.0.2.112", "AS9304 HGC Global Communications Limited", None, "personal", 6.05, "08:50"),
    ("192.0.2.113", "AS9304 HGC Global Communications Limited", None, "personal", 5.09, "08:41"),
    ("192.0.2.114", "AS9304 HGC Global Communications Limited", None, "personal", 4.16, "08:46"),
]

US_BACKUPS = [
    ("198.51.100.166", "198.51.100.166", "El Segundo", "California", "Verizon Business", 9, 6.76, "2026-12-17T09:30:00+08:00", "US"),
    ("198.51.100.22", "198.51.100.22", "Yucaipa", "California", "Charter Communications", 8, 3.96, "2026-12-17T09:35:00+08:00", "US"),
]

EVENTS = [
    ("20:41", "swap", "账号A 换锁：JeffersonCity → US-华盛顿-Seattle-87（198.51.100.87）", "一次命中 · 新节点 2.51 Mbps · IPP 8", "acctA"),
    ("20:29", "retest", "六节点晚间复测：美国降至基线 25–31%，香港 147%", "全量 6/6 存活；判断为晚高峰出口拥堵，暂不换锁", None),
    ("19:56", "backup", "HK 备选固化 14 条", "含 cid、换锁顺序与测速史，HK 主节点掉线时按序试锁", "acctF"),
    ("15:32", "swap", "Muse 兼容性换血：JeffersonCity / ElSegundo 上线", "原节点在 Muse 上断续不可用", None),
    ("14:05", "alert", "午后复测：纽约 Verizon、香港 HGC 阵亡换血", "个人 PC 型节点随主人作息掉线", None),
    ("08:55", "scan", "晨间全量换血：4 条节点上线", "账号A/B/C/D 扫池取优，先扫到合格即停", None),
]

FAILED_SWEEPS = [
    ("acctA", "us", "demo-cid-f1", "gate_ippure", ["ippure_org_datacenter", "ippure_asn_type_hosting"], "203.0.113.201", "Ashburn", "Virginia", "US", "Oracle Corporation", 20, None, None),
    ("acctA", "us", "demo-cid-f2", "gate_ipinfo", ["ipinfo_unavailable"], "203.0.113.202", "San Jose", "California", "US", "Comcast Cable", 12, None, None),
    ("acctA", "us", "demo-cid-f3", "gate_ippure", ["ippure_score_37_gt_10"], "203.0.113.203", "Fremont", "California", "US", "EGIHosting", 37, None, None),
    ("acctB", "us", "demo-cid-f4", "gate_blacklist", ["blacklist_spamhaus_hit"], "203.0.113.204", "Dallas", "Texas", "US", "Charter Communications", 7, 3.12, None),
    ("acctC", "us", "demo-cid-f5", "gate_speed", ["speed_below_minimum_1.42"], "203.0.113.205", "Denver", "Colorado", "US", "Level 3 Parent", 9, 1.42, 18),
    ("acctD", "us", "demo-cid-f6", "create_failed", ["create_failed: ApiError: provider offline"], None, None, None, None, None, None, None, None),
]


def seed_demo(store: Store, vault: KeyVault) -> None:
    """Populate an empty store/vault with the 2026-12-21 snapshot. Idempotent."""
    if store.meta_get("demo") == "1":
        return
    store.meta_set("demo", "1")
    store.meta_set("demo_seeded_at", _ts("20:45"))
    for n in NODES:
        vault.add(n["account"], _fake_key(n["account"][-1].upper()))
    crit = normalize_criteria({"name": "务实档 · 美国", "preset": "pragmatic", "target": "us"})
    store.save_criteria("default", dump_criteria(crit))

    for n in NODES:
        node_data = {
            "name": n["name"], "target": "us" if n["country"] == "US" else n["country"].lower(),
            "provider_cid": n["provider_cid"], "exit_ip": n["exit_ip"], "city": n["city"], "region": n["region"],
            "country": n["country"], "org": n["org"], "asn": None, "isp_class": n["isp_class"],
            "server": n["server"], "port": n["port"], "locked_at": n["locked_at"],
            "baseline_mbps": n["baseline_mbps"], "baseline_note": n["baseline_note"], "baseline_at": n["baseline_at"],
            "status": "active", "notes": "",
        }
        node_id = store.save_node(n["account"], node_data)
        store.add_measurement(
            node_id, n["account"], n["exit_ip"], "lock", n["current"], n["samples"], n["latency"], [n["latency"] - 12, n["latency"], n["latency"] + 9],
            True, note=f"锁定复验 · IPP {n['ippure_score']}", taken_at=n["measured_at"],
        )
        # qualified sweep behind the active node
        store.add_sweep("demo-seed", n["account"], node_data["target"], {
            "provider_cid": n["provider_cid"], "stage": "qualified", "reasons": [], "exit_ip": n["exit_ip"],
            "city": n["city"], "region": n["region"], "country": n["country"], "org": n["org"], "asn": None,
            "isp_class": n["isp_class"], "ippure_score": n["ippure_score"], "residential": 1, "scamalytics": n["scamalytics"],
            "blacklist": n["blacklist"], "speed_median": n["baseline_mbps"], "latency_median": n["latency"],
            "est_bps": 3_000_000, "tier": 3, "measured_at": n["baseline_at"], "payload": {},
        })

    for i, (ip, org, ipp, klass, mbps, when) in enumerate(HK_BACKUPS, 1):
        store.add_sweep("demo-hk", "acctF", "hk", {
            "provider_cid": f"demo-hk-{i:02d}", "stage": "qualified", "reasons": [], "exit_ip": ip,
            "city": "Hong Kong", "region": "Hong Kong", "country": "HK", "org": org, "asn": 9304 if "HGC" in org else 9269,
            "isp_class": klass, "ippure_score": ipp, "residential": 1, "scamalytics": None,
            "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "unknown"},
            "speed_median": mbps, "latency_median": 405 + i * 2, "est_bps": 2_000_000, "tier": 3,
            "measured_at": f"{DEMO_DAY}T{when}:00+08:00", "payload": {},
        })
    for i, (ip, _x, city, region, org, ipp, mbps, when, cc) in enumerate(US_BACKUPS, 1):
        store.add_sweep("demo-us-backup", "acctA", "us", {
            "provider_cid": f"demo-us-{i:02d}", "stage": "qualified", "reasons": [], "exit_ip": ip,
            "city": city, "region": region, "country": cc, "org": org, "asn": None, "isp_class": "infra",
            "ippure_score": ipp, "residential": 1, "scamalytics": 15, "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "unknown"},
            "speed_median": mbps, "latency_median": None, "est_bps": 3_000_000, "tier": 3,
            "measured_at": when, "payload": {},
        })

    for i, (acct, target, cid, stage, reasons, ip, city, region, cc, org, ipp, speed, lat) in enumerate(FAILED_SWEEPS, 1):
        store.add_sweep("demo-fail", acct, target, {
            "provider_cid": cid, "stage": stage, "reasons": reasons, "exit_ip": ip, "city": city,
            "region": region, "country": cc, "org": org, "asn": None, "isp_class": "unknown",
            "ippure_score": ipp, "residential": 1 if stage != "gate_ippure" else 0, "scamalytics": None,
            "blacklist": {"blocklist_de": "clean", "firehol": "clean", "ipsum": "clean", "spamhaus": "hit" if stage == "gate_blacklist" else "unknown"},
            "speed_median": speed, "latency_median": lat, "est_bps": 1_500_000, "tier": 3,
            "measured_at": _ts(f"08:{10 + i * 3:02d}"), "payload": {},
        })

    for hhmm, kind, title, detail, acct in reversed(EVENTS):
        store.add_event(kind, title, detail, acct, ts=_ts(hhmm))


def simulate_retest(store: Store, log_fn=print) -> Dict[str, Any]:
    """Demo-only retest: small local jitter, no network calls."""
    import random
    import time

    from .paths import now_iso

    nodes = store.list_nodes()
    for i, n in enumerate(nodes, 1):
        latest = store.latest_measurement(n["id"])
        base = (latest or {}).get("speed_mbps") or n.get("baseline_mbps") or 2.0
        rnd = random.Random(f"{time.time_ns()}-{n['id']}")
        speed = round(max(0.2, base * rnd.uniform(0.94, 1.06)), 2)
        samples = [round(speed * 0.98, 2), speed, round(speed * 1.02, 2)]
        lat = int(round(float((latest or {}).get("latency_ms") or 520) * rnd.uniform(0.97, 1.03)))
        store.add_measurement(n["id"], n["account"], n["exit_ip"], "retest", speed, samples, lat, [lat - 8, lat, lat + 6], True, "演示复测")
        log_fn(f"[{i}/{len(nodes)}] {n['name']} → {speed:.2f} Mbps · {lat} ms")
        time.sleep(0.35)
    store.add_event("retest", f"全量复测（演示）：{len(nodes)}/{len(nodes)} 存活", "演示数据本地抖动，不发送网络请求")
    return {"tested": len(nodes), "demo": True}


def demo_lock(store: Store, account: str, ref: str, force: bool = False) -> Dict[str, Any]:
    """Demo-only lock/swap against the seeded candidate list."""
    import time
    import uuid

    from .paths import now_iso
    from .scanner import NeedConfirmError, default_node_name
    from .util import country_label

    rows = store.list_sweeps(qualified=True, limit=1000)
    cand = None
    for r in rows:
        if r.get("provider_cid") == ref or r.get("exit_ip") == ref:
            cand = r
            break
    if not cand:
        raise ValueError(f"候选 {ref} 不存在")
    current = store.get_node(account)
    if current and current.get("status") != "dead" and not force:
        raise NeedConfirmError(
            f"锁定会顶掉账号 {account} 当前节点 {current.get('name')}（{current.get('exit_ip')}）。",
            account=account, current={k: current.get(k) for k in ("name", "exit_ip", "status")},
        )
    time.sleep(0.6)
    cc = (cand.get("country") or "US").upper()
    existing = [n.get("name") for n in store.list_nodes() if n.get("account") != account]
    name = default_node_name(cc, cand.get("region") or "", cand.get("city") or "", cand.get("exit_ip") or "", existing)
    speed = cand.get("speed_median") if isinstance(cand.get("speed_median"), (int, float)) else 2.0
    node_data = {
        "name": name, "target": cand.get("target"), "provider_cid": cand.get("provider_cid"),
        "exit_ip": cand.get("exit_ip"), "city": cand.get("city"), "region": cand.get("region"),
        "country": cc, "org": cand.get("org"), "asn": cand.get("asn"), "isp_class": cand.get("isp_class") or "unknown",
        "server": f"demo-{uuid.uuid4().hex[:6]}.edge.invalid", "port": 443, "locked_at": now_iso(),
        "baseline_mbps": speed, "baseline_note": "演示换锁", "baseline_at": now_iso(), "status": "active", "notes": "",
    }
    node_id = store.save_node(account, node_data)
    store.add_measurement(node_id, account, cand.get("exit_ip"), "lock", speed, [round(speed * 0.98, 2), speed, round(speed * 1.02, 2)],
                          cand.get("latency_median") or 480, [cand.get("latency_median") or 480], True, "演示锁定复验")
    old = {k: current.get(k) for k in ("name", "exit_ip")} if current else None
    if old and old.get("exit_ip"):
        store.add_event("swap", f"账号 {account} 换锁：{old.get('name')} → {name}（{cand.get('exit_ip')}）", f"演示操作 · 新节点 {speed} Mbps", account)
    else:
        store.add_event("lock", f"锁定 {name}（{cand.get('exit_ip')}）", f"账号 {account} · {speed} Mbps", account)
    return {"node": store.get_node(account), "old": old}
