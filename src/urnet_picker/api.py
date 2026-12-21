"""Minimal client for the URnetwork partner API used by the picker.

Endpoints used (all JSON, HTTPS only, forced direct so local proxy/TUN
settings cannot hijack API or probe traffic):
  POST /network/find-provider-locations
  POST /network/find-providers2
  POST /network/auth-client
  GET  /network/proxies
  POST /network/remove-client
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests

from .paths import log

BASE = "https://api.bringyour.com"
DIRECT = {"http": None, "https": None}
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class ApiError(RuntimeError):
    pass


@dataclass
class ProxyInfo:
    client_id: str
    auth_token: str
    proxy_host: str
    https_proxy_port: int

    @property
    def server(self) -> str:
        """Clash ``server`` value: lower-case auth token + proxy host."""
        return f"{self.auth_token.lower()}.{self.proxy_host}"

    @property
    def proxy_url(self) -> str:
        return f"https://{self.server}:{self.https_proxy_port}"

    def redacted(self) -> Dict[str, Any]:
        return {
            "client_id": self.client_id,
            "proxy_host": self.proxy_host,
            "https_proxy_port": self.https_proxy_port,
        }


def parse_proxy_info(pc: Dict[str, Any]) -> ProxyInfo:
    return ProxyInfo(
        client_id=str(pc.get("client_id") or ""),
        auth_token=str(pc.get("auth_token") or ""),
        proxy_host=str(pc.get("proxy_host") or ""),
        https_proxy_port=int(pc.get("https_proxy_port") or 0),
    )


class URClient:
    def __init__(self, key: str, account: str = "account"):
        self.key = key
        self.account = account
        self.s = requests.Session()
        self.s.trust_env = False
        self.headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": UA,
        }

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        last_err: Optional[Exception] = None
        timeout = kwargs.pop("timeout", 40)
        for attempt in range(4):
            try:
                r = self.s.request(method, BASE + path, headers=self.headers, proxies=DIRECT, timeout=timeout, **kwargs)
                if r.status_code in (429, 500, 502, 503, 504):
                    wait = 1.5 + attempt * 1.5
                    log(f"{self.account} API {path} status={r.status_code}; retry in {wait:.1f}s")
                    time.sleep(wait)
                    continue
                return r
            except requests.RequestException as exc:
                last_err = exc
                log(f"{self.account} API {path} error={type(exc).__name__}: {exc}")
                time.sleep(1.5 + attempt * 1.5)
        if last_err:
            raise ApiError(f"API 请求失败: {path}: {last_err}")
        raise ApiError(f"API 请求失败（多次重试后）: {path}")

    def post(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        r = self._request("POST", path, json=body)
        if r.status_code != 200:
            raise ApiError(f"POST {path} HTTP {r.status_code}: {r.text[:240]}")
        try:
            return r.json()
        except Exception:
            raise ApiError(f"POST {path} 返回非 JSON: {r.text[:160]}")

    def get(self, path: str) -> Dict[str, Any]:
        r = self._request("GET", path)
        if r.status_code != 200:
            raise ApiError(f"GET {path} HTTP {r.status_code}: {r.text[:240]}")
        try:
            return r.json()
        except Exception:
            raise ApiError(f"GET {path} 返回非 JSON: {r.text[:160]}")

    # ---- pool discovery -------------------------------------------------
    def find_provider_locations(self, query: str) -> List[Dict[str, Any]]:
        j = self.post("/network/find-provider-locations", {"query": query})
        return [x for x in (j.get("locations") or []) if isinstance(x, dict)]

    def find_providers(self, location_ids: List[str], count: int = 40, rank_mode: str = "quality") -> List[Dict[str, Any]]:
        specs = [{"location_id": lid} for lid in location_ids if lid]
        if not specs:
            return []
        j = self.post("/network/find-providers2", {"specs": specs, "count": int(count), "rank_mode": rank_mode})
        return [x for x in (j.get("providers") or []) if isinstance(x, dict)]

    # ---- active sessions ------------------------------------------------
    def active_proxies(self) -> List[Dict[str, Any]]:
        j = self.get("/network/proxies")
        out: List[Dict[str, Any]] = []
        raw = j.get("proxy_client")
        if isinstance(raw, list):
            for pc in raw:
                if isinstance(pc, dict) and pc.get("auth_token"):
                    out.append({"client_id": pc.get("client_id", ""), "proxy_client": pc})
        for c in j.get("clients") or []:
            if not isinstance(c, dict):
                continue
            pc = c.get("proxy_client")
            if isinstance(pc, list):
                for item in pc:
                    if isinstance(item, dict) and item.get("auth_token"):
                        out.append({"client_id": c.get("client_id") or item.get("client_id", ""), "proxy_client": item})
            elif isinstance(pc, dict) and pc.get("auth_token"):
                out.append({"client_id": c.get("client_id") or pc.get("client_id", ""), "proxy_client": pc})
        return out

    def clear_all(self) -> int:
        removed = 0
        for _ in range(4):
            arr = self.active_proxies()
            if not arr:
                return removed
            for item in arr:
                cid = item.get("client_id") or (item.get("proxy_client") or {}).get("client_id")
                if not cid:
                    continue
                try:
                    r = self._request("POST", "/network/remove-client", json={"client_id": cid})
                    if r.status_code == 200:
                        removed += 1
                    else:
                        log(f"{self.account} remove-client {cid} status={r.status_code}")
                except Exception as exc:
                    log(f"{self.account} remove-client {cid} error: {exc}")
            time.sleep(0.4)
        if self.active_proxies():
            raise ApiError(f"{self.account}: 无法清空当前活跃代理")
        return removed

    def create_provider(self, provider_cid: str) -> ProxyInfo:
        """Start the single free-tier session for this account on a provider.

        Free tier allows one active session per account: clear the previous
        one first, create, then read the real active credentials back.
        """
        self.clear_all()
        body = {
            "proxy_config": {
                "initial_device_state": {"location": {"connect_location_id": {"client_id": provider_cid}}}
            }
        }
        self.post("/network/auth-client", body)
        for _ in range(12):
            arr = self.active_proxies()
            if arr:
                return parse_proxy_info(arr[0]["proxy_client"])
            time.sleep(0.5)
        raise ApiError("auth-client 成功但未出现活跃代理")
