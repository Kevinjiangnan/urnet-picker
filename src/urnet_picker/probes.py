"""Network probes executed *through* an exit proxy, plus direct blacklist feeds.

Every probe returns evidence, never guesses. Unknown/unreachable is recorded
as ``unknown`` and never silently turned into a clean result or a mismatch.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import socket
import statistics
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests

from .api import ProxyInfo

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
DIRECT = {"http": None, "https": None}
IPPURE_HEADERS = {
    "User-Agent": UA,
    "Origin": "https://ippure.com",
    "Referer": "https://ippure.com/",
    "Accept": "application/json, text/plain, */*",
}


def _proxy_url(proxy: Any) -> Optional[str]:
    """Accept ProxyInfo, a retest credential object, or a raw URL string."""
    if proxy is None:
        return None
    if isinstance(proxy, str):
        return proxy
    return getattr(proxy, "proxy_url", None)


def _session(proxy: Any = None) -> requests.Session:
    s = requests.Session()
    s.trust_env = False
    url = _proxy_url(proxy)
    if url:
        s.proxies.update({"http": url, "https": url})
    return s


def parse_ip(text: str) -> Optional[str]:
    try:
        return str(ipaddress.ip_address((text or "").strip()))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# exit IP
# ---------------------------------------------------------------------------
def exit_ip_once(proxy: Any, timeout: int = 20) -> str:
    url = _proxy_url(proxy)
    last: Optional[Exception] = None
    for attempt in range(3):
        try:
            r = requests.get(
                "https://api.ipify.org",
                proxies={"http": url, "https": url},
                timeout=timeout,
                headers={"User-Agent": UA},
            )
            if r.status_code == 200:
                ip = parse_ip(r.text)
                if ip:
                    return ip
            last = RuntimeError(f"ipify status={r.status_code}")
        except Exception as exc:
            last = exc
        time.sleep(0.6 + attempt * 0.7)
    raise RuntimeError(f"exit IP lookup failed: {last}")


def exit_ip_checks(proxy: Any, checks: int = 3) -> Tuple[List[str], List[Optional[str]]]:
    ips: List[str] = []
    errors: List[Optional[str]] = []
    for _ in range(max(1, checks)):
        try:
            ips.append(exit_ip_once(proxy))
            errors.append(None)
        except Exception as exc:
            ips.append("")
            errors.append(str(exc)[:140])
        time.sleep(0.35)
    return ips, errors


# ---------------------------------------------------------------------------
# IPPure (browser-signed JSON API)
# ---------------------------------------------------------------------------
def _ippure_query(session: requests.Session, proxy: Any, ip: str, kind: str) -> Dict[str, Any]:
    """Query IPPure with its x-k/x-t HMAC handshake on a keep-alive session."""
    url = f"https://api.ippure.com/api/info/{kind}/{ip}"
    headers = dict(IPPURE_HEADERS)
    k: Optional[str] = None
    server_time: Optional[int] = None
    local_time: Optional[int] = None
    last: Dict[str, Any] = {"ok": False, "error": "no attempt"}
    url_proxy = _proxy_url(proxy)
    for attempt in range(4):
        try:
            if k and server_time is not None and local_time is not None:
                h = dict(IPPURE_HEADERS)
                h["x-k"] = k
                t = server_time + (int(time.time() * 1000) - local_time)
                sig = hmac.new(k.encode(), f"GET-{url}--{t}".encode(), hashlib.sha256).hexdigest()
                h["x-t"] = f"{t}-{sig}"
            else:
                h = headers
            r = session.get(url, headers=h, proxies={"http": url_proxy, "https": url_proxy}, timeout=25)
            try:
                j = r.json()
            except Exception:
                j = {"ok": False, "error": "non-json", "http_status": r.status_code}
            last = j
            if isinstance(j, dict) and j.get("ok"):
                return j
            if r.headers.get("x-k") and r.headers.get("x-t"):
                k = r.headers["x-k"]
                server_time = int(r.headers["x-t"])
                local_time = int(time.time() * 1000)
                time.sleep(0.05)
                continue
            return j if isinstance(j, dict) else {"ok": False, "error": "unexpected_json"}
        except Exception as exc:
            last = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            time.sleep(0.35 + attempt * 0.4)
    return last


def ippure_raw(proxy: Any, ip: str) -> Dict[str, Any]:
    s = _session(proxy)
    try:
        return {
            "basic_resp": _ippure_query(s, proxy, ip, "ip-basic"),
            "risk_resp": _ippure_query(s, proxy, ip, "ip-risk"),
        }
    finally:
        s.close()


def extract_ippure(raw: Dict[str, Any]) -> Dict[str, Any]:
    basic = raw.get("basic_resp") or {}
    risk = raw.get("risk_resp") or {}
    basic_data = basic.get("data") if isinstance(basic, dict) and basic.get("ok") else None
    risk_data = risk.get("data") if isinstance(risk, dict) and risk.get("ok") else None
    out: Dict[str, Any] = {
        "basic_ok": bool(isinstance(basic, dict) and basic.get("ok")),
        "risk_ok": bool(isinstance(risk, dict) and risk.get("ok")),
        "basic_error": basic.get("error") if isinstance(basic, dict) else "bad_response",
        "risk_error": risk.get("error") if isinstance(risk, dict) else "bad_response",
        "my_ip": (basic.get("my_ip") if isinstance(basic, dict) else None) or (risk.get("my_ip") if isinstance(risk, dict) else None),
    }
    if not isinstance(basic_data, dict):
        return out
    asn = basic_data.get("asn") or {}
    geo_all = basic_data.get("geo") or {}
    sources: Dict[str, Any] = {}
    if isinstance(geo_all, dict):
        for source in ("IP2Location", "DB-IP", "MaxMind"):
            g = geo_all.get(source)
            if isinstance(g, dict):
                sources[source] = g
    primary = sources.get("IP2Location") or sources.get("DB-IP") or sources.get("MaxMind") or {}
    score = risk_data.get("risk_score") if isinstance(risk_data, dict) else None
    out.update({
        "ip": basic_data.get("ip"),
        "score": score,
        "residential": bool(asn.get("is_residential")),
        "asn_number": asn.get("number"),
        "as_organization": str(asn.get("organization") or ""),
        "asn_type": str(asn.get("type") or ""),
        "country_code": str(primary.get("country_code") or "").upper(),
        "state": str(primary.get("subdivisions") or ""),
        "city": str(primary.get("city") or ""),
        "geo_sources": sources,
    })
    return out


# ---------------------------------------------------------------------------
# ipinfo (independent second source)
# ---------------------------------------------------------------------------
def ipinfo_lookup(proxy: Any, exit_ip: str) -> Dict[str, Any]:
    """Anonymous ipinfo throttles heavily: 429/406 is retried, then reported."""
    urls = [f"https://ipinfo.io/{exit_ip}/json", "https://ipinfo.io/json"]
    last: Optional[str] = None
    url_proxy = _proxy_url(proxy)
    for url in urls:
        for attempt in range(3):
            try:
                r = requests.get(url, proxies={"http": url_proxy, "https": url_proxy}, timeout=20)
                if r.status_code == 200:
                    try:
                        j = r.json()
                        if isinstance(j, dict):
                            j["_source_url"] = url
                            return j
                    except Exception:
                        return {"error": "non-json", "http_status": 200}
                last = f"http_status={r.status_code}"
                if r.status_code == 429:
                    time.sleep(5 + attempt * 8)
                else:
                    time.sleep(1.5 + attempt * 2)
            except Exception as exc:
                last = f"{type(exc).__name__}: {exc}"
                time.sleep(1.5 + attempt * 2)
    return {"error": last or "unreachable"}


# ---------------------------------------------------------------------------
# blacklists
# ---------------------------------------------------------------------------
class BlacklistChecker:
    """Direct feeds cached under ``<home>/cache`` for 12 hours."""

    TTL = 12 * 3600

    def __init__(self, home: Optional[Path] = None):
        self.cache_dir = (Path(home) / "cache") if home else None
        self.firehol_networks: Optional[List[ipaddress._BaseNetwork]] = None
        self.firehol_error: Optional[str] = None
        self.ipsum_map: Optional[Dict[str, int]] = None
        self.ipsum_error: Optional[str] = None
        self._load()

    @staticmethod
    def _download(url: str, timeout: int = 40) -> Optional[str]:
        try:
            s = _session()
            try:
                r = s.get(url, headers={"User-Agent": UA}, proxies=DIRECT, timeout=timeout)
            finally:
                s.close()
            if r.status_code != 200:
                return None
            text = r.text
            if text.lstrip().startswith("<"):
                return None
            return text
        except Exception:
            return None

    def _cached(self, name: str, urls: Iterable[str]) -> Optional[str]:
        cache_file = self.cache_dir / name if self.cache_dir else None
        if cache_file and cache_file.exists() and (time.time() - cache_file.stat().st_mtime) < self.TTL:
            try:
                txt = cache_file.read_text(encoding="utf-8", errors="replace")
                if txt and not txt.lstrip().startswith("<"):
                    return txt
            except OSError:
                pass
        for url in urls:
            txt = self._download(url)
            if txt:
                if cache_file:
                    try:
                        cache_file.parent.mkdir(parents=True, exist_ok=True)
                        cache_file.write_text(txt, encoding="utf-8")
                    except OSError:
                        pass
                return txt
        return None

    def _load(self) -> None:
        txt = self._cached("firehol_level1.netset", [
            "https://iplists.firehol.org/files/firehol_level1.netset",
            "https://cdn.jsdelivr.net/gh/firehol/blocklist-ipsets@master/firehol_level1.netset",
            "https://raw.githubusercontent.com/firehol/blocklist-ipsets/master/firehol_level1.netset",
        ])
        if txt:
            nets = []
            for line in txt.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    nets.append(ipaddress.ip_network(line, strict=False))
                except Exception:
                    continue
            self.firehol_networks = nets
        else:
            self.firehol_error = "download_failed_or_html"

        itxt = self._cached("ipsum.txt", [
            "https://cdn.jsdelivr.net/gh/stamparm/ipsum@master/ipsum.txt",
            "https://raw.githubusercontent.com/stamparm/ipsum/master/ipsum.txt",
            "https://cdn.statically.io/gh/stamparm/ipsum/master/ipsum.txt",
        ])
        if itxt:
            d: Dict[str, int] = {}
            for line in itxt.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) >= 2:
                    try:
                        d[parts[0]] = int(parts[1])
                    except ValueError:
                        pass
            self.ipsum_map = d
        else:
            self.ipsum_error = "download_failed_or_html"

    def check_firehol(self, ip: str) -> Dict[str, Any]:
        if self.firehol_networks is None:
            return {"status": "unknown", "error": self.firehol_error or "not_loaded"}
        try:
            addr = ipaddress.ip_address(ip)
        except Exception:
            return {"status": "unknown", "error": "bad_ip"}
        for net in self.firehol_networks:
            if addr in net:
                return {"status": "hit", "list": "firehol_level1"}
        return {"status": "clean", "list": "firehol_level1"}

    def check_ipsum(self, ip: str) -> Dict[str, Any]:
        if self.ipsum_map is None:
            return {"status": "unknown", "error": self.ipsum_error or "not_loaded"}
        if ip in self.ipsum_map:
            return {"status": "hit", "score": self.ipsum_map[ip]}
        return {"status": "clean"}

    @staticmethod
    def check_blocklist_de(ip: str) -> Dict[str, Any]:
        # format=json is mandatory; without it the endpoint returns HTML.
        url = f"https://api.blocklist.de/getscore?ip={ip}&format=json"
        try:
            s = _session()
            try:
                r = s.get(url, headers={"User-Agent": UA}, proxies=DIRECT, timeout=25)
            finally:
                s.close()
            if r.status_code != 200:
                return {"status": "unknown", "http_status": r.status_code}
            try:
                j = r.json()
            except Exception:
                return {"status": "unknown", "error": "non-json"}
            if not isinstance(j, dict) or "attacks" not in j or "reports" not in j:
                return {"status": "unknown", "error": "unexpected_json"}
            attacks = int(j.get("attacks") or 0)
            reports = int(j.get("reports") or 0)
            return {"status": "hit" if (attacks > 0 or reports > 0) else "clean", "attacks": attacks, "reports": reports}
        except Exception as exc:
            return {"status": "unknown", "error": f"{type(exc).__name__}: {exc}"}

    @staticmethod
    def check_spamhaus(ip: str) -> Dict[str, Any]:
        """Web check is usually Cloudflare-challenged; DNS ZEN lookup is supplemental.

        PBL (dynamic/policy range) entries are NOT treated as malicious hits.
        """
        web: Dict[str, Any] = {"status": "unknown"}
        try:
            s = _session()
            try:
                r = s.get(
                    f"https://check.spamhaus.org/results?query={ip}",
                    headers={"User-Agent": UA, "Accept": "text/html"},
                    proxies=DIRECT,
                    timeout=25,
                )
            finally:
                s.close()
            text = (r.text or "").lower()
            if r.status_code == 200 and "just a moment" not in text and "cloudflare" not in text[:2500]:
                if "not listed" in text or "no results" in text:
                    web = {"status": "clean", "source": "web"}
                elif "listed" in text:
                    web = {"status": "hit", "source": "web"}
                else:
                    web = {"status": "unknown", "reason": "unparsed"}
            else:
                web = {"status": "unknown", "http_status": r.status_code, "reason": "challenge_or_html"}
        except Exception as exc:
            web = {"status": "unknown", "error": f"{type(exc).__name__}: {exc}"}

        dns: Dict[str, Any] = {"status": "unknown"}
        try:
            rev = ".".join(reversed(ip.split(".")))
            zen = socket.gethostbyname(f"{rev}.zen.spamhaus.org")
            dns = {"status": "listed", "zen": zen}
            last_octet = int(zen.split(".")[-1]) if zen.startswith("127.0.0.") else None
            if last_octet in (10, 11):
                dns["category"] = "pbl_policy"
            elif last_octet in (2, 3):
                dns["category"] = "sbl_or_css"
            elif last_octet in (4, 5, 6, 7):
                dns["category"] = "xbl"
            else:
                dns["category"] = "other"
        except socket.gaierror:
            dns = {"status": "not_resolved"}
        except Exception as exc:
            dns = {"status": "dns_error", "error": f"{type(exc).__name__}: {exc}"}

        if web.get("status") == "hit" or dns.get("category") in ("sbl_or_css", "xbl"):
            status = "hit"
        elif web.get("status") == "clean":
            status = "clean"
        else:
            status = "unknown"
        return {"status": status, "web": web, "dns": dns}

    def check_all(self, ip: str, selected: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        want = set(selected)
        out: Dict[str, Dict[str, Any]] = {}
        if "blocklist_de" in want:
            out["blocklist_de"] = self.check_blocklist_de(ip)
        if "firehol" in want:
            out["firehol"] = self.check_firehol(ip)
        if "ipsum" in want:
            out["ipsum"] = self.check_ipsum(ip)
        if "spamhaus" in want:
            out["spamhaus"] = self.check_spamhaus(ip)
        return out


# ---------------------------------------------------------------------------
# soft reference: Scamalytics risk score (page parse, may be challenged)
# ---------------------------------------------------------------------------
def scamalytics_score(ip: str, proxy: Any = None) -> Dict[str, Any]:
    url = f"https://scamalytics.com/ip/{ip}"
    targets = [DIRECT]
    purl = _proxy_url(proxy)
    if purl:
        targets.append({"http": purl, "https": purl})
    for proxies in targets:
        try:
            s = _session()
            try:
                r = s.get(url, headers={"User-Agent": UA, "Accept": "text/html"}, proxies=proxies, timeout=30)
            finally:
                s.close()
            text = r.text or ""
            if r.status_code != 200 or "just a moment" in text.lower():
                continue
            m = re.search(r"Fraud Score:\s*(\d+)", text)
            if not m:
                m = re.search(r'"score"\s*:\s*"(\d+)"', text)
            if m:
                return {"status": "ok", "score": int(m.group(1))}
        except Exception:
            continue
    return {"status": "unknown"}


# ---------------------------------------------------------------------------
# latency & speed (through proxy)
# ---------------------------------------------------------------------------
def latency_ms(proxy: Any, runs: int = 5) -> Dict[str, Any]:
    s = _session(proxy)
    vals: List[float] = []
    try:
        for _ in range(max(1, runs)):
            t0 = time.perf_counter()
            try:
                r = s.get("https://speed.cloudflare.com/__down?bytes=1", timeout=20)
                _ = r.content
                if r.status_code == 200:
                    vals.append((time.perf_counter() - t0) * 1000.0)
            except Exception:
                pass
            time.sleep(0.12)
    finally:
        s.close()
    if not vals:
        return {"values_ms": [], "median_ms": None}
    return {"values_ms": [round(x, 1) for x in vals], "median_ms": round(statistics.median(vals), 1)}


def speed_once(proxy: Any, bytes_n: int = 5_000_000, max_seconds: float = 50.0) -> Dict[str, Any]:
    s = _session(proxy)
    t0 = time.perf_counter()
    total = 0
    status = None
    try:
        with s.get(f"https://speed.cloudflare.com/__down?bytes={bytes_n}", stream=True, timeout=(10, 25)) as r:
            status = r.status_code
            if r.status_code != 200:
                return {"ok": False, "http_status": r.status_code, "bytes": 0, "mbps": None}
            for chunk in r.iter_content(chunk_size=65536):
                if chunk:
                    total += len(chunk)
                if time.perf_counter() - t0 > max_seconds:
                    break
        dt = time.perf_counter() - t0
        mbps = total * 8.0 / dt / 1_000_000.0 if dt > 0 else 0.0
        return {
            "ok": total >= bytes_n,
            "http_status": status,
            "bytes": total,
            "seconds": round(dt, 3),
            "mbps": round(mbps, 2),
            "partial": total < bytes_n,
        }
    except Exception as exc:
        dt = time.perf_counter() - t0
        mbps = round(total * 8.0 / dt / 1_000_000.0, 2) if dt > 0 and total else None
        return {
            "ok": False,
            "http_status": status,
            "bytes": total,
            "seconds": round(dt, 3),
            "mbps": mbps,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        s.close()


def speed_median(proxy: Any, runs: int = 3, bytes_n: int = 5_000_000) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    for i in range(max(1, runs)):
        r = speed_once(proxy, bytes_n=bytes_n)
        results.append(r)
        time.sleep(0.2)
    vals = [x["mbps"] for x in results if isinstance(x.get("mbps"), (int, float))]
    med = round(statistics.median(vals), 2) if len(vals) >= max(1, runs) else None
    if len(vals) >= max(1, runs) and runs == 1:
        med = round(vals[0], 2)
    return {"runs": results, "median_mbps": med}
