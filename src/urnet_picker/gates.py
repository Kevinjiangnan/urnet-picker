"""Pure gate evaluation: criteria + collected evidence -> pass/fail + reasons.

No network here. Everything is deterministic so it can be unit tested with
recorded evidence fixtures.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any, Dict, List, Optional, Tuple

DATACENTER_KEYWORDS = [
    "ionos", "pbiaas", "aws", "amazon", "azure", "microsoft", "google cloud",
    "google llc", "digitalocean", "digital ocean", "ovh", "hetzner", "linode",
    "vultr", "contabo", "oracle", "alibaba", "aliyun", "tencent", "huawei cloud",
    "cloudflare", "akamai", "fastly", "choopa", "m247", "leaseweb", "datacamp",
    "hostinger", "namecheap", "colocrossing", "psychz", "quadranet", "incapsula",
    "constant company", "hostodo", "hostwinds", "rackspace", "softlayer", "internap",
    "equinix", "datacenter", "data center", "colocation", "dedicated server",
    "vps", "hosting", "server", "cloud", "vpn", "proxy", "tor exit",
    "serverius", "worldstream", "nforce", "serverhub", "servers.com", "phoenix nap",
    "tzulo", "fdcservers", "oneprovider", "cogent", "level3", "lumen",
    "gcore", "scaleway", "upcloud", "kamatera", "netcup", "strato", "manitu",
    "hosteurope", "webtropia", "aixit", "first-colo", "first colo", "myloc",
    "plusserver", "noris", "dogado", "combell", "nexus", "datadog", "sakura",
    "idcf", "kddi web", "nifty", "conoha", "egihosting", "3xk", "zouter", "hytron",
    "lshiy", "h2nexus", "skylink",
]

# Heuristic only — used for ranking ("prefer infra_first"), never a gate.
_INFRA_HINTS = [
    "atlas networks", "rcn", "charter", "spectrum", "versatel", "hkbn",
    "hong kong broadband", "hgc", "comcast", "verizon", "at&t", "cox",
    "google fiber", "telstra", "deutsche telekom", "telefonica", "orange",
    "british telecom", "bt group", "kddi", "ntt", "swisscom", "virgin media",
    "proximus", "kpn", "mediacom", "glide",
]
_PERSONAL_HINTS = ["glide", "mediacom"]
_PERSONAL_NETS = [ipaddress.ip_network("95.175.0.0/16"), ipaddress.ip_network("5.151.0.0/16")]

BLACKLIST_LABELS = {
    "blocklist_de": "blocklist.de",
    "firehol": "FireHOL L1",
    "ipsum": "IPSum",
    "spamhaus": "Spamhaus",
}


def is_datacenter_org(org: str) -> bool:
    s = (org or "").lower()
    return any(k in s for k in DATACENTER_KEYWORDS)


def norm_region(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def classify_isp(org: str, asn: Any = None, ip: str = "") -> str:
    """Heuristic stability class: 'infra' | 'personal' | 'unknown'.

    Observed in real runs: always-on ISP/backbone segments (Atlas, RCN, Versatel,
    HKBN …) outlive home-PC style peers, while some residential resellers
    (Glide / Mediacom segments) drop when the host machine sleeps. This is a
    soft preference only; it never rejects a candidate.
    """
    s = (org or "").lower()
    if any(h in s for h in _PERSONAL_HINTS):
        return "personal"
    try:
        addr = ipaddress.ip_address(ip) if ip else None
        if addr and any(addr in net for net in _PERSONAL_NETS):
            return "personal"
    except Exception:
        pass
    if any(h in s for h in _INFRA_HINTS):
        return "infra"
    return "unknown"


def _ippure_reasons(ipp: Dict[str, Any], criteria: Dict[str, Any]) -> List[str]:
    reasons: List[str] = []
    hard = criteria["hard"]
    target = criteria["target"]
    if not ipp.get("basic_ok"):
        reasons.append("ippure_unavailable_basic")
    if not ipp.get("risk_ok"):
        reasons.append("ippure_unavailable_risk")
    if not reasons and ipp.get("my_ip") and ipp.get("ip") and ipp.get("my_ip") != ipp.get("ip"):
        reasons.append("ippure_my_ip_mismatch")
    if hard.get("residential") and not ipp.get("residential"):
        reasons.append("ippure_not_residential")
    score = ipp.get("score")
    score_max = hard.get("ippure_score_max")
    if score_max is not None:
        if not isinstance(score, (int, float)):
            reasons.append("ippure_score_missing")
        elif score > score_max:
            reasons.append(f"ippure_score_{score}_gt_{score_max}")
    org = ipp.get("as_organization") or ""
    if is_datacenter_org(org):
        reasons.append("ippure_org_datacenter")
    if str(ipp.get("asn_type") or "").lower() in {"hosting", "datacenter", "data_center", "cdn"}:
        reasons.append("ippure_asn_type_hosting")
    cc = str(ipp.get("country_code") or "").upper()
    if cc != target["country"]:
        reasons.append(f"ippure_country_{cc or 'unknown'}")
    if target.get("state") and norm_region(ipp.get("state") or "") != norm_region(target["state"]):
        reasons.append(f"ippure_state_{ipp.get('state') or 'unknown'}")
    return reasons


def _ipinfo_reasons(ipinfo: Dict[str, Any], criteria: Dict[str, Any], exit_ip: str) -> List[str]:
    reasons: List[str] = []
    target = criteria["target"]
    if not isinstance(ipinfo, dict) or ipinfo.get("error"):
        return ["ipinfo_unavailable"]
    if ipinfo.get("ip") and exit_ip and ipinfo.get("ip") != exit_ip:
        reasons.append("ipinfo_ip_mismatch")
    cc = str(ipinfo.get("country") or "").upper()
    if cc != target["country"]:
        reasons.append(f"ipinfo_country_{cc or 'unknown'}")
    if target.get("state") and norm_region(ipinfo.get("region") or "") != norm_region(target["state"]):
        reasons.append(f"ipinfo_state_{ipinfo.get('region') or 'unknown'}")
    if is_datacenter_org(str(ipinfo.get("org") or "")):
        reasons.append("ipinfo_org_datacenter")
    return reasons


def _blacklist_hits(bl: Dict[str, Dict[str, Any]], criteria: Dict[str, Any]) -> Tuple[List[str], List[str], List[str]]:
    """Only 'hit' rejects. 'unknown' is recorded explicitly, never guessed."""
    selected = criteria["hard"].get("blocklists") or []
    hits: List[str] = []
    unknown: List[str] = []
    clean: List[str] = []
    for name in selected:
        item = (bl or {}).get(name) or {}
        st = item.get("status")
        if st == "hit":
            hits.append(f"blacklist_{name}_hit")
        elif st == "clean":
            clean.append(name)
        else:
            unknown.append(name)
    return hits, unknown, clean


RETRYABLE_CODES = {
    "exit_ip_lookup_failed", "ippure_unavailable_basic", "ippure_unavailable_risk",
    "ipinfo_unavailable", "speed_unknown",
}


def evaluate_gates(evidence: Dict[str, Any], criteria: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluate all hard gates in staged order and return a verdict.

    Result:
      passed: bool
      stage:  'qualified' | 'gate_ip' | 'gate_ippure' | 'gate_ipinfo' | 'gate_blacklist' | 'gate_speed'
      reasons: list of machine-readable codes (empty when passed)
      warnings: soft notes, e.g. blacklist sources that returned unknown
      retryable: True when the failure looks like a transient probe issue
    """
    hard = criteria["hard"]
    checks = int(hard.get("ip_checks") or 3)
    ip_checks = list(evidence.get("ip_checks") or [])
    exit_ip = evidence.get("exit_ip") or (ip_checks[0] if ip_checks and all(ip_checks) and len(set(ip_checks)) == 1 else None)

    ip_reasons: List[str] = []
    if len(ip_checks) < checks:
        ip_reasons.append("exit_ip_lookup_failed")
    elif any(not x for x in ip_checks[:checks]):
        ip_reasons.append("exit_ip_lookup_failed")
    elif len(set(ip_checks[:checks])) != 1:
        ip_reasons.append("exit_ip_inconsistent")
    if ip_reasons:
        return {"passed": False, "stage": "gate_ip", "reasons": ip_reasons, "warnings": [], "retryable": True, "exit_ip": exit_ip}

    geo = hard.get("geo_sources") or []
    warnings: List[str] = []

    if "ippure" in geo:
        ipp = evidence.get("ippure") or {}
        reasons = _ippure_reasons(ipp, criteria)
        if reasons:
            retry = any(r in RETRYABLE_CODES for r in reasons)
            return {"passed": False, "stage": "gate_ippure", "reasons": reasons, "warnings": warnings, "retryable": retry, "exit_ip": exit_ip}

    if "ipinfo" in geo:
        reasons = _ipinfo_reasons(evidence.get("ipinfo") or {}, criteria, exit_ip or "")
        if reasons:
            return {"passed": False, "stage": "gate_ipinfo", "reasons": reasons, "warnings": warnings, "retryable": any(r in RETRYABLE_CODES for r in reasons), "exit_ip": exit_ip}

    hits, bl_unknown, bl_clean = _blacklist_hits(evidence.get("blacklists") or {}, criteria)
    for name in bl_unknown:
        warnings.append(f"blacklist_{name}_unknown")
    if hits:
        return {"passed": False, "stage": "gate_blacklist", "reasons": hits, "warnings": warnings, "retryable": False, "exit_ip": exit_ip}

    sp = evidence.get("speed") or {}
    runs = sp.get("runs") or []
    need_runs = int(hard.get("speed_runs") or 3)
    median = sp.get("median_mbps")
    speed_reasons: List[str] = []
    if not isinstance(median, (int, float)):
        speed_reasons.append("speed_unknown")
    elif len(runs) < need_runs:
        speed_reasons.append("speed_insufficient_runs")
    elif median < float(hard.get("speed_min_mbps") or 0):
        speed_reasons.append(f"speed_below_minimum_{median:.2f}")
    if speed_reasons:
        return {"passed": False, "stage": "gate_speed", "reasons": speed_reasons, "warnings": warnings, "retryable": any(r in RETRYABLE_CODES or r.startswith("speed_") for r in speed_reasons), "exit_ip": exit_ip}

    scam = (evidence.get("scamalytics") or {}).get("score")
    if isinstance(scam, (int, float)) and scam >= 75:
        warnings.append(f"scamalytics_high_{int(scam)}")

    return {"passed": True, "stage": "qualified", "reasons": [], "warnings": warnings, "retryable": False, "exit_ip": exit_ip, "blacklist_unknown": bl_unknown, "blacklist_clean": bl_clean}


def describe_reason(code: str) -> str:
    """Chinese, plain-language label for a reason code (UI helper)."""
    if not code:
        return ""
    fixed = {
        "exit_ip_inconsistent": "出口 IP 三次不一致",
        "exit_ip_lookup_failed": "出口 IP 查不到",
        "ippure_unavailable_basic": "IPPure 基础查询失败",
        "ippure_unavailable_risk": "IPPure 风险分查询失败",
        "ippure_my_ip_mismatch": "IPPure 看到的出口 IP 对不上",
        "ippure_not_residential": "IPPure 判定非住宅",
        "ippure_score_missing": "IPPure 缺风险分",
        "ippure_org_datacenter": "运营商是机房",
        "ippure_asn_type_hosting": "ASN 类型是机房/托管",
        "ipinfo_unavailable": "ipinfo 限流或不可达",
        "ipinfo_ip_mismatch": "ipinfo 出口 IP 对不上",
        "ipinfo_org_datacenter": "ipinfo 复核为机房",
        "ipinfo_country_unknown": "ipinfo 缺国家",
        "speed_unknown": "测速失败",
        "speed_insufficient_runs": "测速次数不足",
    }
    if code in fixed:
        return fixed[code]
    if code.startswith("ippure_score_"):
        m = re.match(r"ippure_score_(\d+)_gt_(\d+)", code)
        if m:
            return f"IPPure 风险分 {m.group(1)} 超过上限 {m.group(2)}"
        return f"IPPure 风险分 {code.rsplit('_', 1)[-1]}"
    if code.startswith("ippure_country_"):
        return f"IPPure 国家为 {code.split('_')[-1]}"
    if code.startswith("ippure_state_"):
        return f"IPPure 州/省为 {code[len('ippure_state_'):] or '未知'}"
    if code.startswith("ipinfo_country_"):
        return f"ipinfo 国家为 {code.split('_')[-1]}"
    if code.startswith("ipinfo_state_"):
        return f"ipinfo 州/省为 {code[len('ipinfo_state_'):] or '未知'}"
    if code.startswith("blacklist_") and code.endswith("_hit"):
        name = code[len("blacklist_"):-4]
        return f"{BLACKLIST_LABELS.get(name, name)} 命中黑名单"
    if code.startswith("speed_below_minimum_"):
        return f"测速中位 {code.rsplit('_', 1)[-1]} Mbps 低于门槛"
    if code.startswith("scamalytics_high_"):
        return f"Scamalytics 风险分偏高（{code.rsplit('_', 1)[-1]}）"
    if code.startswith("create_failed"):
        return "建立会话失败"
    return code
