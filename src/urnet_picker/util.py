"""Small shared text helpers."""
from __future__ import annotations

import re
from typing import Dict, List, Tuple

KEY_RE = re.compile(r"^urn_[A-Za-z0-9_-]{6,}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,23}$")

COUNTRY_NAMES = {
    "US": "美国",
    "HK": "香港",
    "DE": "德国",
    "GB": "英国",
    "JP": "日本",
    "SG": "新加坡",
    "CA": "加拿大",
    "AU": "澳大利亚",
    "FR": "法国",
    "NL": "荷兰",
    "KR": "韩国",
    "TW": "中国台湾",
}

# US states / DE states commonly seen; fall back to the raw name.
REGION_NAMES_ZH = {
    "california": "加州",
    "texas": "德州",
    "washington": "华盛顿",
    "new york": "纽约",
    "virginia": "弗吉尼亚",
    "missouri": "密苏里",
    "illinois": "伊利诺伊",
    "oregon": "俄勒冈",
    "florida": "佛罗里达",
    "georgia": "佐治亚",
    "arizona": "亚利桑那",
    "colorado": "科罗拉多",
    "north carolina": "北卡罗来纳",
    "new jersey": "新泽西",
    "pennsylvania": "宾夕法尼亚",
    "ohio": "俄亥俄",
    "michigan": "密歇根",
    "massachusetts": "马萨诸塞",
    "brandenburg": "勃兰登堡",
    "berlin": "柏林",
    "bayern": "巴伐利亚",
    "bavaria": "巴伐利亚",
    "hessen": "黑森",
    "nordrhein-westfalen": "北莱茵-威斯特法伦",
}


def country_label(code: str) -> str:
    return COUNTRY_NAMES.get((code or "").upper(), (code or "?").upper())


def region_label(region: str) -> str:
    r = (region or "").strip()
    return REGION_NAMES_ZH.get(r.lower(), r)


def target_summary(criteria: dict) -> str:
    t = criteria.get("target") or {}
    cc = (t.get("country") or "").upper()
    state = (t.get("state") or "").strip()
    parts = [country_label(cc)]
    parts.append(region_label(state) if state else "不限州")
    return " · ".join(parts)


def mask_key(key: str) -> str:
    if not key:
        return "—"
    if len(key) <= 12:
        return key[:3] + "…" + key[-2:]
    return f"{key[:7]}…{key[-4:]}"


def parse_key_lines(text: str, existing_names: List[str] | None = None) -> Tuple[List[Tuple[str, str]], List[str]]:
    """Parse pasted keys.

    Accepted per line (``#`` starts a comment):
      ``name: urn_xxx`` / ``name=urn_xxx`` / ``name urn_xxx`` / bare ``urn_xxx``
    Bare keys get an auto name ``acct1``, ``acct2`` … avoiding existing names.
    Returns (pairs, error_messages).
    """
    pairs: List[Tuple[str, str]] = []
    errors: List[str] = []
    taken = set(existing_names or [])
    auto_idx = 1
    for lineno, raw in enumerate((text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name = ""
        key = ""
        if ":" in line:
            a, b = line.split(":", 1)
            name, key = a.strip(), b.strip()
        elif "=" in line:
            a, b = line.split("=", 1)
            name, key = a.strip(), b.strip()
        elif " " in line or "\t" in line:
            parts = line.split()
            if len(parts) == 2:
                name, key = parts[0].strip(), parts[1].strip()
            else:
                errors.append(f"第 {lineno} 行格式无法识别（应为 名称: urn_xxx，或单独一行 urn_xxx）")
                continue
        else:
            key = line
        if not KEY_RE.match(key or ""):
            errors.append(f"第 {lineno} 行不是合法密钥（应以 urn_ 开头、仅含字母数字，且长度足够）")
            continue
        if not name:
            while f"acct{auto_idx}" in taken:
                auto_idx += 1
            name = f"acct{auto_idx}"
            taken.add(name)
            auto_idx += 1
        if not NAME_RE.match(name):
            errors.append(f"第 {lineno} 行账号名不合法：{name!r}（仅限字母数字、- 和 _，最长 24 个字符）")
            continue
        taken.add(name)
        pairs.append((name, key))
    return pairs, errors


def esc(s: object) -> str:
    """Minimal HTML escape for report fragments."""
    return (
        str(s if s is not None else "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def fmt_speed(v: object) -> str:
    if isinstance(v, (int, float)):
        return f"{v:.2f} Mbps"
    return "—"
