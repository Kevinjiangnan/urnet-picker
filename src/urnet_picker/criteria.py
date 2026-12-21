"""Screening criteria: presets, YAML parsing, validation.

Criteria is plain data so a human or an agent can hand one file to the tool.
Unknown keys are rejected loudly instead of being silently ignored.
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from .util import target_summary


class CriteriaError(ValueError):
    """User-facing criteria problem (Chinese message)."""


PRESETS: Dict[str, Dict[str, Any]] = {
    "pragmatic": {
        "label": "务实档",
        "description": "IPPure 住宅且 ≤10 分，测速中位 ≥2.0 Mbps；够用、命中率高。",
        "hard": {
            "ip_checks": 3,
            "geo_sources": ["ippure", "ipinfo"],
            "residential": True,
            "ippure_score_max": 10,
            "blocklists": ["blocklist_de", "firehol", "ipsum", "spamhaus"],
            "speed_min_mbps": 2.0,
            "speed_runs": 3,
            "speed_bytes": 5000000,
            "latency_runs": 5,
        },
        "prefer": {"isp_class": "infra_first", "rank_by": "speed"},
        "strategy": "until_first",
    },
    "strict": {
        "label": "严格档",
        "description": "IPPure 住宅且 ≤5 分，测速中位 ≥4.0 Mbps；宁可多扫，不降标准。",
        "hard": {
            "ip_checks": 3,
            "geo_sources": ["ippure", "ipinfo"],
            "residential": True,
            "ippure_score_max": 5,
            "blocklists": ["blocklist_de", "firehol", "ipsum", "spamhaus"],
            "speed_min_mbps": 4.0,
            "speed_runs": 3,
            "speed_bytes": 5000000,
            "latency_runs": 5,
        },
        "prefer": {"isp_class": "infra_first", "rank_by": "speed"},
        "strategy": "until_first",
    },
}

# Short aliases for common targets.
TARGET_ALIASES: Dict[str, Dict[str, Any]] = {
    "us": {"country": "US", "state": None},
    "usa": {"country": "US", "state": None},
    "hk": {"country": "HK", "state": None},
    "de": {"country": "DE", "state": None},
    "ca": {"country": "US", "state": "California"},
    "uk": {"country": "GB", "state": None},
    "jp": {"country": "JP", "state": None},
    "sg": {"country": "SG", "state": None},
}

KNOWN_TOP = {"name", "preset", "target", "count", "hard", "prefer", "strategy", "pool_queries", "note"}
KNOWN_HARD = {
    "ip_checks", "geo_sources", "residential", "ippure_score_max", "blocklists",
    "speed_min_mbps", "speed_runs", "speed_bytes", "latency_runs",
}
KNOWN_PREFER = {"isp_class", "rank_by"}
ALLOWED_GEO = {"ippure", "ipinfo"}
ALLOWED_BLOCKLISTS = {"blocklist_de", "firehol", "ipsum", "spamhaus"}
ALLOWED_STRATEGY = {"until_first", "whole_pool"}


def default_criteria(preset: str = "pragmatic", target: str = "us") -> Dict[str, Any]:
    if preset not in PRESETS:
        raise CriteriaError(f"未知档位 {preset!r}，可选：{', '.join(PRESETS)}")
    base = copy.deepcopy(PRESETS[preset])
    tgt = _normalize_target(TARGET_ALIASES.get(target.lower(), {"country": target.upper(), "state": None}))
    return {
        "name": preset,
        "preset": preset,
        "target": tgt,
        "count": 1,
        "hard": base["hard"],
        "prefer": base["prefer"],
        "strategy": base["strategy"],
        "pool_queries": [],
    }


def _normalize_target(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, str):
        alias = TARGET_ALIASES.get(raw.strip().lower())
        if alias:
            return dict(alias)
        if len(raw.strip()) == 2:
            return {"country": raw.strip().upper(), "state": None}
        raise CriteriaError(f"无法识别的 target: {raw!r}。请写成 {{country: US, state: null}} 或 us/hk/de/ca 这类别名。")
    if not isinstance(raw, dict):
        raise CriteriaError("target 必须是对象，例如 {country: US, state: null}")
    extra = set(raw) - {"country", "state"}
    if extra:
        raise CriteriaError(f"target 含未知字段: {', '.join(sorted(extra))}")
    cc = str(raw.get("country") or "").strip().upper()
    if len(cc) != 2 or not cc.isalpha():
        raise CriteriaError("target.country 必须是两位国家/地区代码，例如 US、HK、DE")
    state = raw.get("state")
    if state is not None and not isinstance(state, str):
        raise CriteriaError("target.state 只能是字符串或 null")
    return {"country": cc, "state": (state.strip() or None) if isinstance(state, str) else None}


def _merge(base: Dict[str, Any], over: Dict[str, Any]) -> Dict[str, Any]:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def normalize_criteria(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Fill defaults and validate. Raises CriteriaError with a readable message."""
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise CriteriaError("条件文件顶层必须是 YAML 映射（key: value）。")
    extra_top = set(data) - KNOWN_TOP
    if extra_top:
        raise CriteriaError(f"条件含未知顶层字段: {', '.join(sorted(extra_top))}。允许: {', '.join(sorted(KNOWN_TOP))}")

    preset = str(data.get("preset") or "pragmatic").lower()
    if preset not in PRESETS:
        raise CriteriaError(f"未知档位 preset={preset!r}，可选：{', '.join(PRESETS)}")
    out = default_criteria(preset)
    if "name" in data and data["name"]:
        out["name"] = str(data["name"]).strip()[:40] or preset

    if "target" in data and data["target"] is not None:
        out["target"] = _normalize_target(data["target"])

    if "count" in data and data["count"] is not None:
        try:
            count = int(data["count"])
        except Exception:
            raise CriteriaError("count 必须是正整数")
        if not (1 <= count <= 20):
            raise CriteriaError("count 需在 1–20 之间")
        out["count"] = count

    if "hard" in data and data["hard"] is not None:
        hard = data["hard"]
        if not isinstance(hard, dict):
            raise CriteriaError("hard 必须是映射")
        extra = set(hard) - KNOWN_HARD
        if extra:
            raise CriteriaError(f"hard 含未知字段: {', '.join(sorted(extra))}")
        _merge(out["hard"], hard)

    if "prefer" in data and data["prefer"] is not None:
        pref = data["prefer"]
        if not isinstance(pref, dict):
            raise CriteriaError("prefer 必须是映射")
        extra = set(pref) - KNOWN_PREFER
        if extra:
            raise CriteriaError(f"prefer 含未知字段: {', '.join(sorted(extra))}")
        _merge(out["prefer"], pref)

    if "strategy" in data and data["strategy"] is not None:
        out["strategy"] = str(data["strategy"])

    if "pool_queries" in data:
        pq = data["pool_queries"] or []
        if not isinstance(pq, list) or not all(isinstance(x, str) for x in pq):
            raise CriteriaError("pool_queries 必须是字符串列表")
        out["pool_queries"] = [x.strip() for x in pq if x.strip()][:20]

    if "note" in data and data["note"] is not None:
        out["note"] = str(data["note"])[:200]

    validate_criteria(out)
    return out


def validate_criteria(c: Dict[str, Any]) -> None:
    h = c["hard"]
    try:
        if not (1 <= int(h["ip_checks"]) <= 5):
            raise CriteriaError("hard.ip_checks 需在 1–5 之间")
        if not isinstance(h["geo_sources"], list) or not h["geo_sources"] or set(h["geo_sources"]) - ALLOWED_GEO:
            raise CriteriaError(f"hard.geo_sources 只能取 {sorted(ALLOWED_GEO)}（非空列表）")
        if not isinstance(h["residential"], bool):
            raise CriteriaError("hard.residential 必须是 true/false")
        score_max = h["ippure_score_max"]
        if score_max is not None:
            score_max = int(score_max)
            if not (0 <= score_max <= 100):
                raise CriteriaError("hard.ippure_score_max 需在 0–100 之间（或 null 表示不限）")
            h["ippure_score_max"] = score_max
        if not isinstance(h["blocklists"], list) or set(h["blocklists"]) - ALLOWED_BLOCKLISTS:
            raise CriteriaError(f"hard.blocklists 只能包含 {sorted(ALLOWED_BLOCKLISTS)} 的子集")
        sp = float(h["speed_min_mbps"])
        if sp < 0 or sp > 1000:
            raise CriteriaError("hard.speed_min_mbps 需在 0–1000 之间")
        h["speed_min_mbps"] = sp
        if not (1 <= int(h["speed_runs"]) <= 10):
            raise CriteriaError("hard.speed_runs 需在 1–10 之间")
        h["speed_runs"] = int(h["speed_runs"])
        if not (200_000 <= int(h["speed_bytes"]) <= 50_000_000):
            raise CriteriaError("hard.speed_bytes 需在 200000–50000000 之间")
        h["speed_bytes"] = int(h["speed_bytes"])
        if not (1 <= int(h["latency_runs"]) <= 10):
            raise CriteriaError("hard.latency_runs 需在 1–10 之间")
        h["latency_runs"] = int(h["latency_runs"])
    except CriteriaError:
        raise
    except Exception as exc:
        raise CriteriaError(f"hard 数值字段有误: {exc}")
    p = c["prefer"]
    if p.get("isp_class") not in ("infra_first", "none"):
        raise CriteriaError("prefer.isp_class 只能是 infra_first 或 none")
    if p.get("rank_by") not in ("speed", "latency"):
        raise CriteriaError("prefer.rank_by 只能是 speed 或 latency")
    if c["strategy"] not in ALLOWED_STRATEGY:
        raise CriteriaError(f"strategy 只能是 {sorted(ALLOWED_STRATEGY)}")


def criteria_from_yaml(text: str) -> Dict[str, Any]:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise CriteriaError(f"YAML 解析失败: {exc}")
    return normalize_criteria(data or {})


def load_criteria(path: Path) -> Dict[str, Any]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise CriteriaError(f"读不到条件文件 {path}: {exc}")
    return criteria_from_yaml(text)


def dump_criteria(c: Dict[str, Any]) -> str:
    # Keep a readable, stable key order.
    ordered = {k: c[k] for k in ("name", "preset", "target", "count", "strategy", "hard", "prefer", "pool_queries") if k in c}
    return yaml.safe_dump(ordered, allow_unicode=True, sort_keys=False)


def summarize(c: Dict[str, Any]) -> Dict[str, Any]:
    h = c["hard"]
    return {
        "name": c.get("name", "custom"),
        "preset": c["preset"],
        "preset_label": PRESETS[c["preset"]]["label"],
        "target": c["target"],
        "target_text": target_summary(c),
        "count": c["count"],
        "strategy": c["strategy"],
        "speed_min_mbps": h["speed_min_mbps"],
        "ippure_score_max": h["ippure_score_max"],
        "ip_checks": h["ip_checks"],
        "speed_runs": h["speed_runs"],
        "speed_bytes": h["speed_bytes"],
        "blocklists": h["blocklists"],
        "geo_sources": h["geo_sources"],
        "isp_class": c["prefer"]["isp_class"],
    }


def target_id(c: Dict[str, Any]) -> str:
    """Stable store key for a target, e.g. ``us`` / ``us-california`` / ``hk``."""
    import re

    t = c["target"]
    base = str(t["country"]).lower()
    if t.get("state"):
        base += "-" + re.sub(r"[^a-z0-9]+", "-", str(t["state"]).lower()).strip("-")
    return base


def criteria_for_target(base: Dict[str, Any], target: str) -> Dict[str, Any]:
    """Clone ``base`` criteria but retarget it (e.g. 'hk', 'us-california')."""
    out = copy.deepcopy(base)
    parts = [p for p in str(target or "").split("-") if p]
    if not parts:
        return out
    cc = parts[0].upper()
    state = " ".join(w.capitalize() for w in parts[1:]) if len(parts) > 1 else None
    out["target"] = {"country": cc, "state": state}
    return out


def criteria_checklist(c: Dict[str, Any]) -> List[str]:
    """Plain-language checklist for UI / reports."""
    h = c["hard"]
    target = target_summary(c)
    lines = [
        f"目标：{target} · {c['count']} 条",
        f"出口 IP 连续 {h['ip_checks']} 次一致",
    ]
    if "ipinfo" in h["geo_sources"]:
        lines.append("地区双源一致：IPPure ＋ ipinfo")
    else:
        lines.append("地区：IPPure 单源")
    if h["residential"]:
        sc = "不限分" if h["ippure_score_max"] is None else f"≤{h['ippure_score_max']} 分"
        lines.append(f"真住宅：IPPure 判住宅且 {sc}，排除机房")
    if h["blocklists"]:
        lines.append(f"黑名单 {len(h['blocklists'])} 项无命中（被拦截记“未知”）")
    lines.append(f"测速中位 ≥ {h['speed_min_mbps']:.1f} Mbps（{h['speed_bytes'] // 1_000_000} MB × {h['speed_runs']} 次）")
    if c["prefer"]["isp_class"] == "infra_first":
        lines.append("排序偏好：基础设施型 ISP 优先")
    return lines
