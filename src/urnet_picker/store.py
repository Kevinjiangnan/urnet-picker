"""SQLite state store: accounts, pools, sweeps, locked nodes, measurements, events."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .paths import db_path, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS accounts (
  name TEXT PRIMARY KEY,
  label TEXT,
  created_at TEXT,
  locked_node_id INTEGER,
  last_scan_at TEXT
);
CREATE TABLE IF NOT EXISTS pools (
  target TEXT NOT NULL,
  provider_cid TEXT NOT NULL,
  location_id TEXT,
  location_name TEXT,
  tier INTEGER,
  estimated_bps INTEGER,
  ip_family TEXT,
  location_json TEXT,
  source TEXT,
  first_seen TEXT,
  last_seen TEXT,
  PRIMARY KEY (target, provider_cid)
);
CREATE TABLE IF NOT EXISTS sweeps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT,
  account TEXT,
  target TEXT,
  provider_cid TEXT,
  stage TEXT,
  reasons TEXT,
  exit_ip TEXT,
  city TEXT,
  region TEXT,
  country TEXT,
  org TEXT,
  asn TEXT,
  isp_class TEXT,
  ippure_score INTEGER,
  residential INTEGER,
  scamalytics INTEGER,
  blacklist TEXT,
  speed_median REAL,
  latency_median REAL,
  est_bps INTEGER,
  tier INTEGER,
  measured_at TEXT,
  payload TEXT
);
CREATE INDEX IF NOT EXISTS idx_sweeps_target_stage ON sweeps(target, stage);
CREATE INDEX IF NOT EXISTS idx_sweeps_account ON sweeps(account, target);
CREATE TABLE IF NOT EXISTS nodes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account TEXT NOT NULL UNIQUE,
  name TEXT,
  target TEXT,
  provider_cid TEXT,
  exit_ip TEXT,
  city TEXT,
  region TEXT,
  country TEXT,
  org TEXT,
  asn TEXT,
  isp_class TEXT,
  server TEXT,
  port INTEGER,
  locked_at TEXT,
  baseline_mbps REAL,
  baseline_note TEXT,
  baseline_at TEXT,
  status TEXT DEFAULT 'unknown',
  notes TEXT
);
CREATE TABLE IF NOT EXISTS measurements (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  node_id INTEGER NOT NULL,
  account TEXT,
  exit_ip TEXT,
  taken_at TEXT,
  kind TEXT,
  speed_mbps REAL,
  speed_samples TEXT,
  latency_ms REAL,
  latency_samples TEXT,
  alive INTEGER,
  note TEXT
);
CREATE INDEX IF NOT EXISTS idx_meas_node ON measurements(node_id, taken_at);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT,
  kind TEXT,
  title TEXT,
  detail TEXT,
  account TEXT
);
CREATE TABLE IF NOT EXISTS criteria (
  name TEXT PRIMARY KEY,
  content TEXT,
  updated_at TEXT
);
"""

NODE_FIELDS = [
    "name", "target", "provider_cid", "exit_ip", "city", "region", "country", "org", "asn",
    "isp_class", "server", "port", "locked_at", "baseline_mbps", "baseline_note", "baseline_at", "status", "notes",
]


def _loads(text: Any, default: Any) -> Any:
    if text is None:
        return default
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except Exception:
        return default


class Store:
    def __init__(self, home: Path):
        self.home = Path(home)
        self.path = db_path(self.home)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.path), timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        return con

    def _init(self) -> None:
        con = self._connect()
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
            con.commit()
        finally:
            con.close()

    # ---- meta -----------------------------------------------------------
    def meta_get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        con = self._connect()
        try:
            row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default
        finally:
            con.close()

    def meta_set(self, key: str, value: str) -> None:
        con = self._connect()
        try:
            con.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            con.commit()
        finally:
            con.close()

    # ---- accounts -------------------------------------------------------
    def upsert_account(self, name: str, label: Optional[str] = None) -> None:
        con = self._connect()
        try:
            con.execute(
                "INSERT INTO accounts(name, label, created_at) VALUES(?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET label=COALESCE(excluded.label, accounts.label)",
                (name, label or name, now_iso()),
            )
            con.commit()
        finally:
            con.close()

    def touch_scan(self, account: str) -> None:
        con = self._connect()
        try:
            con.execute("UPDATE accounts SET last_scan_at=? WHERE name=?", (now_iso(), account))
            con.commit()
        finally:
            con.close()

    def get_account(self, name: str) -> Optional[Dict[str, Any]]:
        con = self._connect()
        try:
            row = con.execute(
                "SELECT a.*, n.name AS node_name, n.exit_ip AS node_ip, n.status AS node_status, n.country AS node_country, n.city AS node_city "
                "FROM accounts a LEFT JOIN nodes n ON n.id = a.locked_node_id WHERE a.name=?",
                (name,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    def list_accounts(self) -> List[Dict[str, Any]]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT a.*, n.name AS node_name, n.exit_ip AS node_ip, n.status AS node_status, "
                "n.country AS node_country, n.city AS node_city, n.provider_cid AS node_cid "
                "FROM accounts a LEFT JOIN nodes n ON n.id = a.locked_node_id ORDER BY a.name"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    # ---- nodes (active locked node per account) -------------------------
    def save_node(self, account: str, node: Dict[str, Any]) -> int:
        """Replace the locked node for an account (old credentials become invalid)."""
        self.upsert_account(account)
        values = {k: node.get(k) for k in NODE_FIELDS}
        values.setdefault("status", "unknown")
        values["locked_at"] = values.get("locked_at") or now_iso()
        con = self._connect()
        try:
            con.execute("DELETE FROM nodes WHERE account=?", (account,))
            cols = ["account"] + NODE_FIELDS
            params = [account] + [values.get(k) for k in NODE_FIELDS]
            cur = con.execute(
                f"INSERT INTO nodes({', '.join(cols)}) VALUES({', '.join('?' for _ in cols)})", params
            )
            nid = int(cur.lastrowid)
            con.execute("UPDATE accounts SET locked_node_id=? WHERE name=?", (nid, account))
            con.commit()
            return nid
        finally:
            con.close()

    def list_nodes(self) -> List[Dict[str, Any]]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT n.*, a.label AS account_label FROM nodes n LEFT JOIN accounts a ON a.name=n.account "
                "ORDER BY (n.baseline_mbps IS NULL), n.baseline_mbps DESC, n.account"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    def get_node(self, account: str) -> Optional[Dict[str, Any]]:
        con = self._connect()
        try:
            row = con.execute("SELECT * FROM nodes WHERE account=?", (account,)).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    def get_node_by_id(self, node_id: int) -> Optional[Dict[str, Any]]:
        con = self._connect()
        try:
            row = con.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    def update_node(self, node_id: int, **fields: Any) -> None:
        allowed = {k: v for k, v in fields.items() if k in NODE_FIELDS or k == "status"}
        if not allowed:
            return
        con = self._connect()
        try:
            sets = ", ".join(f"{k}=?" for k in allowed)
            con.execute(f"UPDATE nodes SET {sets} WHERE id=?", list(allowed.values()) + [node_id])
            con.commit()
        finally:
            con.close()

    # ---- measurements ---------------------------------------------------
    def add_measurement(self, node_id: int, account: Optional[str], exit_ip: Optional[str], kind: str,
                        speed_mbps: Optional[float], speed_samples: Any, latency_ms: Optional[float],
                        latency_samples: Any, alive: Optional[bool], note: str = "", taken_at: Optional[str] = None) -> int:
        con = self._connect()
        try:
            cur = con.execute(
                "INSERT INTO measurements(node_id, account, exit_ip, taken_at, kind, speed_mbps, speed_samples, latency_ms, latency_samples, alive, note) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (node_id, account, exit_ip, taken_at or now_iso(), kind, speed_mbps,
                 json.dumps(speed_samples, ensure_ascii=False), latency_ms,
                 json.dumps(latency_samples, ensure_ascii=False),
                 None if alive is None else (1 if alive else 0), note),
            )
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()

    @staticmethod
    def _measurement(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        d["speed_samples"] = _loads(d.get("speed_samples"), [])
        d["latency_samples"] = _loads(d.get("latency_samples"), [])
        d["alive"] = None if d.get("alive") is None else bool(d.get("alive"))
        return d

    def measurements(self, node_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM measurements WHERE node_id=? ORDER BY taken_at DESC, id DESC LIMIT ?", (node_id, limit)).fetchall()
            return [self._measurement(r) for r in rows]
        finally:
            con.close()

    def latest_measurement(self, node_id: int) -> Optional[Dict[str, Any]]:
        items = self.measurements(node_id, limit=1)
        return items[0] if items else None

    # ---- sweeps -----------------------------------------------------------
    def add_sweep(self, run_id: str, account: str, target: str, rec: Dict[str, Any]) -> int:
        con = self._connect()
        try:
            cur = con.execute(
                "INSERT INTO sweeps(run_id, account, target, provider_cid, stage, reasons, exit_ip, city, region, country, org, asn, "
                "isp_class, ippure_score, residential, scamalytics, blacklist, speed_median, latency_median, est_bps, tier, measured_at, payload) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, account, target, rec.get("provider_cid"), rec.get("stage"), json.dumps(rec.get("reasons") or [], ensure_ascii=False),
                    rec.get("exit_ip"), rec.get("city"), rec.get("region"), rec.get("country"), rec.get("org"), rec.get("asn"),
                    rec.get("isp_class"), rec.get("ippure_score"), rec.get("residential"), rec.get("scamalytics"),
                    json.dumps(rec.get("blacklist") or {}, ensure_ascii=False), rec.get("speed_median"), rec.get("latency_median"),
                    rec.get("est_bps"), rec.get("tier"), rec.get("measured_at") or now_iso(), json.dumps(rec.get("payload") or {}, ensure_ascii=False),
                ),
            )
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()

    @staticmethod
    def _sweep(row: sqlite3.Row, include_payload: bool = False) -> Dict[str, Any]:
        d = dict(row)
        d["reasons"] = _loads(d.get("reasons"), [])
        d["blacklist"] = _loads(d.get("blacklist"), {})
        d["residential"] = None if d.get("residential") is None else bool(d.get("residential"))
        d["qualified"] = d.get("stage") == "qualified"
        if include_payload:
            d["payload"] = _loads(d.get("payload"), {})
        else:
            d.pop("payload", None)
        return d

    def list_sweeps(self, target: Optional[str] = None, account: Optional[str] = None,
                    qualified: Optional[bool] = None, limit: int = 500, include_payload: bool = False) -> List[Dict[str, Any]]:
        where, params = [], []
        if target:
            where.append("target=?")
            params.append(target)
        if account:
            where.append("account=?")
            params.append(account)
        if qualified is True:
            where.append("stage='qualified'")
        elif qualified is False:
            where.append("stage!='qualified'")
        sql = "SELECT * FROM sweeps" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        con = self._connect()
        try:
            rows = con.execute(sql, params).fetchall()
            return [self._sweep(r, include_payload) for r in rows]
        finally:
            con.close()

    def get_sweep(self, sweep_id: int) -> Optional[Dict[str, Any]]:
        con = self._connect()
        try:
            row = con.execute("SELECT * FROM sweeps WHERE id=?", (sweep_id,)).fetchone()
            return self._sweep(row, include_payload=True) if row else None
        finally:
            con.close()

    def qualified_backups(self, target: str, exclude_cids: Iterable[str] = (), exclude_ips: Iterable[str] = (),
                          rank_by: str = "speed", limit: int = 50) -> List[Dict[str, Any]]:
        """Qualified candidates not currently locked, ordered best-first."""
        ex_c = set(exclude_cids or [])
        ex_i = set(exclude_ips or [])
        rows = self.list_sweeps(target=target, qualified=True, limit=1000)
        seen = set()
        out = []
        for r in rows:
            cid = r.get("provider_cid")
            ip = r.get("exit_ip")
            if not cid or cid in ex_c or (ip and ip in ex_i) or cid in seen:
                continue
            seen.add(cid)
            out.append(r)
        if rank_by == "latency":
            out.sort(key=lambda x: (x.get("latency_median") is None, x.get("latency_median") or 1e9, -(x.get("speed_median") or 0)))
        else:
            out.sort(key=lambda x: (x.get("speed_median") is None, -(x.get("speed_median") or 0), x.get("ippure_score") if x.get("ippure_score") is not None else 99))
        return out[:limit]

    def stage_counts(self, target: Optional[str] = None) -> Dict[str, int]:
        con = self._connect()
        try:
            if target:
                rows = con.execute("SELECT stage, COUNT(*) AS n FROM sweeps WHERE target=? GROUP BY stage", (target,)).fetchall()
            else:
                rows = con.execute("SELECT stage, COUNT(*) AS n FROM sweeps GROUP BY stage").fetchall()
            return {r["stage"]: int(r["n"]) for r in rows}
        finally:
            con.close()

    def distinct_sweep_targets(self) -> List[str]:
        con = self._connect()
        try:
            return [r["target"] for r in con.execute("SELECT DISTINCT target FROM sweeps ORDER BY target").fetchall()]
        finally:
            con.close()

    # ---- pools ------------------------------------------------------------
    def add_pool_items(self, target: str, items: Iterable[Dict[str, Any]], source: str = "") -> int:
        now = now_iso()
        added = 0
        con = self._connect()
        try:
            for p in items:
                cid = p.get("client_id") or p.get("provider_cid")
                if not cid:
                    continue
                loc = p.get("location") if isinstance(p.get("location"), dict) else _loads(p.get("location_json"), {})
                try:
                    tier = int(p.get("tier")) if p.get("tier") is not None else None
                except Exception:
                    tier = None
                try:
                    bps = int(p.get("estimated_bps") if p.get("estimated_bps") is not None else p.get("estimated_bytes_per_second"))
                except Exception:
                    bps = None
                cur = con.execute(
                    "INSERT INTO pools(target, provider_cid, location_id, location_name, tier, estimated_bps, ip_family, location_json, source, first_seen, last_seen) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(target, provider_cid) DO UPDATE SET "
                    "tier=COALESCE(excluded.tier, pools.tier), estimated_bps=COALESCE(excluded.estimated_bps, pools.estimated_bps), "
                    "location_json=CASE WHEN excluded.location_json NOT IN ('', '{}') THEN excluded.location_json ELSE pools.location_json END, "
                    "last_seen=excluded.last_seen",
                    (target, cid, str(loc.get("location_id") or p.get("location_id") or ""), str(loc.get("name") or p.get("location_name") or ""),
                     tier, bps, str(p.get("ip_family") or ""), json.dumps(loc, ensure_ascii=False), source, now, now),
                )
                if cur.rowcount:
                    added += 1
            con.commit()
        finally:
            con.close()
        return added

    def pool_count(self, target: str) -> int:
        con = self._connect()
        try:
            return int(con.execute("SELECT COUNT(*) AS n FROM pools WHERE target=?", (target,)).fetchone()["n"])
        finally:
            con.close()

    def untested_pool(self, target: str, account: str, limit: int = 1000) -> List[Dict[str, Any]]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT p.* FROM pools p WHERE p.target=? AND NOT EXISTS ("
                "SELECT 1 FROM sweeps s WHERE s.target=p.target AND s.account=? AND s.provider_cid=p.provider_cid"
                ") LIMIT ?",
                (target, account, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["location"] = _loads(d.get("location_json"), {})
                out.append(d)
            return out
        finally:
            con.close()

    # ---- events -----------------------------------------------------------
    def add_event(self, kind: str, title: str, detail: str = "", account: Optional[str] = None, ts: Optional[str] = None) -> None:
        con = self._connect()
        try:
            con.execute("INSERT INTO events(ts, kind, title, detail, account) VALUES(?, ?, ?, ?, ?)",
                        (ts or now_iso(), kind, title, detail or "", account))
            con.commit()
        finally:
            con.close()

    def list_events(self, limit: int = 30) -> List[Dict[str, Any]]:
        con = self._connect()
        try:
            rows = con.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            con.close()

    # ---- criteria ---------------------------------------------------------
    def save_criteria(self, name: str, content: str) -> None:
        con = self._connect()
        try:
            con.execute("INSERT INTO criteria(name, content, updated_at) VALUES(?, ?, ?) "
                        "ON CONFLICT(name) DO UPDATE SET content=excluded.content, updated_at=excluded.updated_at",
                        (name, content, now_iso()))
            con.commit()
        finally:
            con.close()

    def get_criteria(self, name: str = "default") -> Optional[Dict[str, Any]]:
        con = self._connect()
        try:
            row = con.execute("SELECT * FROM criteria WHERE name=?", (name,)).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    def today_event_count(self, kinds: Iterable[str]) -> int:
        today = datetime.now().date().isoformat()
        kinds = list(kinds)
        if not kinds:
            return 0
        con = self._connect()
        try:
            marks = ",".join("?" for _ in kinds)
            row = con.execute(f"SELECT COUNT(*) AS n FROM events WHERE substr(ts,1,10)=? AND kind IN ({marks})",
                              [today] + kinds).fetchone()
            return int(row["n"])
        finally:
            con.close()
