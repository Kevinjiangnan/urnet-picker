"""Offline unit tests for urnet-picker (no network, no real keys)."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import requests  # noqa: E402
import yaml  # noqa: E402

from urnet_picker import exporter, gates, scanner  # noqa: E402
from urnet_picker.criteria import (  # noqa: E402
    CriteriaError, criteria_for_target, criteria_from_yaml, default_criteria,
    dump_criteria, normalize_criteria, target_id,
)
from urnet_picker.demo import seed_demo  # noqa: E402
from urnet_picker.keys import KeyVault  # noqa: E402
from urnet_picker.paths import ensure_home  # noqa: E402
from urnet_picker.store import Store  # noqa: E402
from urnet_picker.util import mask_key, parse_key_lines, target_summary  # noqa: E402
from urnet_picker.web.server import make_server  # noqa: E402


def passing_evidence():
    return {
        "ip_checks": ["198.51.100.17", "198.51.100.17", "198.51.100.17"],
        "exit_ip": "198.51.100.17",
        "ippure": {
            "basic_ok": True, "risk_ok": True, "my_ip": "198.51.100.17", "ip": "198.51.100.17",
            "residential": True, "score": 1, "as_organization": "RCN", "asn_number": 6079,
            "asn_type": "broadband", "country_code": "US", "state": "Texas", "city": "Pharr",
        },
        "ipinfo": {"ip": "198.51.100.17", "country": "US", "region": "Texas", "city": "Pharr", "org": "AS6079 RCN"},
        "blacklists": {
            "blocklist_de": {"status": "clean"},
            "firehol": {"status": "clean"},
            "ipsum": {"status": "clean"},
            "spamhaus": {"status": "unknown"},
        },
        "speed": {"median_mbps": 5.25, "runs": [{"mbps": 5.1}, {"mbps": 5.25}, {"mbps": 5.4}]},
        "latency": {"median_ms": 410.0},
        "scamalytics": {"status": "ok", "score": 14},
    }


class CriteriaTests(unittest.TestCase):
    def test_default_preset_and_targets(self):
        c = default_criteria("pragmatic", "us")
        self.assertEqual(c["target"], {"country": "US", "state": None})
        self.assertEqual(target_id(c), "us")
        self.assertEqual(c["hard"]["ippure_score_max"], 10)
        self.assertEqual(c["hard"]["speed_min_mbps"], 2.0)
        self.assertEqual(criteria_for_target(c, "us-california")["target"], {"country": "US", "state": "California"})
        self.assertEqual(target_id(criteria_for_target(c, "us-california")), "us-california")
        self.assertIn("美国", target_summary(c))

    def test_yaml_minimal_and_unknown_field_rejected(self):
        c = criteria_from_yaml("preset: strict\ntarget: hk\nhard:\n  speed_min_mbps: 3.5\n")
        self.assertEqual(c["target"]["country"], "HK")
        self.assertEqual(c["hard"]["speed_min_mbps"], 3.5)
        self.assertEqual(c["hard"]["ippure_score_max"], 5)  # from strict preset
        with self.assertRaises(CriteriaError) as ctx:
            criteria_from_yaml("target: us\nunknown_key: 1\n")
        self.assertIn("unknown_key", str(ctx.exception))
        with self.assertRaises(CriteriaError):
            criteria_from_yaml("target: {country: USA, state: null}\n")
        with self.assertRaises(CriteriaError):
            normalize_criteria({"hard": {"speed_min_mbps": "fast"}})

    def test_round_trip_dump(self):
        c = default_criteria("pragmatic", "us")
        c2 = criteria_from_yaml(dump_criteria(c))
        self.assertEqual(c, c2)


class KeyVaultTests(unittest.TestCase):
    def test_parse_lines_variants(self):
        text = "# comment\nacctA: urn_AAAAAAAAAAAA\n\nacctB = urn_BBBBBBBBBBBBBBBB\nacctC urn_CCCCCCCCCCCCCCCC\nurn_DDDDDDDDDDDDDDDD\nbad line here extra\nnot-a-key\n"
        pairs, errors = parse_key_lines(text)
        self.assertEqual([n for n, _ in pairs], ["acctA", "acctB", "acctC", "acct1"])
        self.assertEqual(len(errors), 2)
        self.assertEqual(mask_key("urn_AAAAAAAAAAAAAAAA"), "urn_AAA…AAAA")

    def test_import_mask_dedupe_remove(self):
        with tempfile.TemporaryDirectory() as td:
            home = ensure_home(Path(td))
            vault = KeyVault(home)
            res = vault.import_text("acctA: urn_AAAAAAAAAAAA\nacctB: urn_BBBBBBBBBBBBBB\nacctC: urn_AAAAAAAAAAAA\n")
            self.assertEqual(res["added"], ["acctA", "acctB"])
            self.assertTrue(any(s["name"] == "acctC" for s in res["skipped"]))
            masked = vault.masked()
            self.assertTrue(all("AAAA" == m["masked"].replace("…", "")[-4:] for m in masked if m["name"] == "acctA"))
            self.assertNotIn("urn_AAAAAAAAAAAA", json.dumps(masked))
            self.assertTrue(vault.remove("acctB"))
            self.assertEqual(vault.names(), ["acctA"])

    def test_keys_json_not_plaintext_in_db(self):
        with tempfile.TemporaryDirectory() as td:
            home = ensure_home(Path(td))
            store = Store(home)
            vault = KeyVault(home)
            vault.import_text("acctA: urn_ZZZZZZZZZZZZZZZZ\n")
            store.upsert_account("acctA")
            self.assertNotIn("urn_ZZZZZZZZZZZZZZZZ", store.path.read_bytes().decode("latin-1"))


class GateTests(unittest.TestCase):
    def setUp(self):
        self.c = default_criteria("pragmatic", "us")

    def test_pass(self):
        v = gates.evaluate_gates(passing_evidence(), self.c)
        self.assertTrue(v["passed"])
        self.assertEqual(v["stage"], "qualified")
        self.assertEqual(v["reasons"], [])
        self.assertEqual(v["blacklist_unknown"], ["spamhaus"])

    def test_ip_inconsistent(self):
        ev = passing_evidence()
        ev["ip_checks"] = ["1.2.3.4", "1.2.3.4", "5.6.7.8"]
        v = gates.evaluate_gates(ev, self.c)
        self.assertFalse(v["passed"])
        self.assertEqual(v["stage"], "gate_ip")
        self.assertIn("exit_ip_inconsistent", v["reasons"])

    def test_ippure_datacenter_and_score(self):
        ev = passing_evidence()
        ev["ippure"]["as_organization"] = "Oracle Cloud"
        v = gates.evaluate_gates(ev, self.c)
        self.assertEqual(v["stage"], "gate_ippure")
        self.assertIn("ippure_org_datacenter", v["reasons"])
        ev = passing_evidence()
        ev["ippure"]["score"] = 42
        v = gates.evaluate_gates(ev, self.c)
        self.assertIn("ippure_score_42_gt_10", v["reasons"])

    def test_non_residential_and_state(self):
        ev = passing_evidence()
        ev["ippure"]["residential"] = False
        self.assertIn("ippure_not_residential", gates.evaluate_gates(ev, self.c)["reasons"])
        ca_target = criteria_for_target(self.c, "us-california")
        ev = passing_evidence()
        ev["ippure"]["state"] = "Nevada"
        ev["ipinfo"]["region"] = "California"
        self.assertIn("ippure_state_Nevada", gates.evaluate_gates(ev, ca_target)["reasons"])
        ev = passing_evidence()
        ev["ippure"]["state"] = "California"
        ev["ipinfo"]["region"] = "California"
        # Both sources now California, target CA -> pass
        v = gates.evaluate_gates(ev, ca_target)
        self.assertTrue(v["passed"], v)

    def test_ipinfo_unavailable_is_retryable_not_country_mismatch(self):
        ev = passing_evidence()
        ev["ipinfo"] = {"error": "http_status=429"}
        v = gates.evaluate_gates(ev, self.c)
        self.assertEqual(v["stage"], "gate_ipinfo")
        self.assertEqual(v["reasons"], ["ipinfo_unavailable"])
        self.assertTrue(v["retryable"])

    def test_blacklist_unknown_not_fail_hit_fails(self):
        ev = passing_evidence()
        ev["blacklists"]["firehol"] = {"status": "unknown"}
        v = gates.evaluate_gates(ev, self.c)
        self.assertTrue(v["passed"])
        self.assertIn("blacklist_firehol_unknown", v["warnings"])
        ev = passing_evidence()
        ev["blacklists"]["spamhaus"] = {"status": "hit"}
        v = gates.evaluate_gates(ev, self.c)
        self.assertEqual(v["stage"], "gate_blacklist")
        self.assertIn("blacklist_spamhaus_hit", v["reasons"])

    def test_speed_gate(self):
        ev = passing_evidence()
        ev["speed"] = {"median_mbps": 1.2, "runs": [{"mbps": 1.1}, {"mbps": 1.2}, {"mbps": 1.3}]}
        v = gates.evaluate_gates(ev, self.c)
        self.assertEqual(v["stage"], "gate_speed")
        self.assertIn("speed_below_minimum_1.20", v["reasons"])
        ev = passing_evidence()
        ev["speed"] = {"median_mbps": None, "runs": []}
        self.assertEqual(gates.evaluate_gates(ev, self.c)["reasons"], ["speed_unknown"])

    def test_datacenter_keyword_and_isp_class(self):
        self.assertTrue(gates.is_datacenter_org("IONOS SE"))
        self.assertTrue(gates.is_datacenter_org("Oracle Corporation"))
        self.assertFalse(gates.is_datacenter_org("Atlas Networks"))
        self.assertEqual(gates.classify_isp("Atlas Networks", None, "198.51.100.87"), "infra")
        self.assertEqual(gates.classify_isp("Glide", None, ""), "personal")
        self.assertEqual(gates.classify_isp("Unknown ISP", None, ""), "unknown")
        self.assertEqual(gates.classify_isp("Some ISP", None, "95.175.129.76"), "personal")


class StoreAndExportTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.home = ensure_home(Path(self.td.name))
        self.store = Store(self.home)
        self.vault = KeyVault(self.home)

    def tearDown(self):
        self.td.cleanup()

    def test_demo_seed_overview_and_export(self):
        seed_demo(self.store, self.vault)
        ov = exporter.build_overview(self.store, self.vault)
        self.assertEqual(ov["stats"]["nodes_total"], 6)
        self.assertEqual(ov["stats"]["nodes_alive"], 6)
        self.assertEqual(ov["stats"]["qualified_backups"], 16)
        self.assertEqual(ov["verdict"]["level"], "warning")
        self.assertIn("25–31%", ov["verdict"]["text"])
        # no credentials in overview JSON
        self.assertNotIn("demo-pharr.edge.invalid", json.dumps(ov))
        self.assertTrue(all("server" not in n and "port" not in n for n in ov["nodes"]))
        # export clash
        res = exporter.export_clash(self.store)
        cfg = yaml.safe_load(Path(res["path"]).read_text(encoding="utf-8"))
        self.assertEqual(len(cfg["proxies"]), 6)
        self.assertIn("DIRECT", cfg["proxy-groups"][0]["proxies"])
        self.assertTrue(cfg["rules"][0].startswith("MATCH,"))
        self.assertIn("demo-pharr.edge.invalid", Path(res["path"]).read_text(encoding="utf-8"))
        # backup on second export
        res2 = exporter.export_clash(self.store)
        self.assertTrue(res2["backup"] and Path(res2["backup"]).exists())
        # report has no credentials
        rep = exporter.markdown_report(self.store)
        self.assertNotIn("demo-pharr.edge.invalid", rep)
        self.assertIn("IPPure", rep)

    def test_backups_order_and_exclusions(self):
        seed_demo(self.store, self.vault)
        backups = self.store.qualified_backups("hk", exclude_cids={"demo-hk-01"}, limit=5)
        self.assertTrue(len(backups) >= 3)
        speeds = [b["speed_median"] for b in backups]
        self.assertEqual(speeds, sorted(speeds, reverse=True))
        self.assertNotIn("demo-hk-01", [b["provider_cid"] for b in backups])

    def test_store_node_and_measurement_roundtrip(self):
        nid = self.store.save_node("acctX", {"name": "US-Test", "exit_ip": "1.2.3.4", "server": "s.example", "port": 443, "baseline_mbps": 5.0, "status": "active"})
        self.store.add_measurement(nid, "acctX", "1.2.3.4", "retest", 3.0, [2.9, 3.0, 3.1], 300, [300], True, "")
        latest = self.store.latest_measurement(nid)
        self.assertEqual(latest["speed_mbps"], 3.0)
        self.assertEqual(latest["speed_samples"], [2.9, 3.0, 3.1])
        self.assertTrue(latest["alive"])
        n = self.store.get_node("acctX")
        self.assertEqual(n["name"], "US-Test")

    def test_scanner_helpers(self):
        self.assertEqual(scanner.default_node_name("US", "Washington", "Seattle", "1.2.3.4", []), "US-华盛顿-Seattle")
        self.assertEqual(scanner.default_node_name("US", "Washington", "Seattle", "1.2.3.4", ["US-华盛顿-Seattle"]), "US-华盛顿-Seattle-4")
        items = [
            {"provider_cid": "a", "tier": 1, "estimated_bps": 9_000_000},
            {"provider_cid": "b", "tier": 3, "estimated_bps": 1_000_000},
            {"provider_cid": "c", "tier": 3, "estimated_bps": 8_000_000},
        ]
        ordered = scanner.order_for_scan(items, "resfirst", seed=1)
        self.assertEqual(ordered[0]["provider_cid"], "b")
        self.assertEqual([x["provider_cid"] for x in scanner.order_for_scan(items, "bpsasc")], ["b", "c", "a"])


class WebAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.td = tempfile.TemporaryDirectory()
        home = ensure_home(Path(cls.td.name))
        cls.httpd, cls.app = make_server(home, 0, demo=True)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.td.cleanup()

    def test_requires_token_cookie(self):
        r = requests.get(self.base + "/api/overview")
        self.assertEqual(r.status_code, 401)
        s = requests.Session()
        r = s.get(self.base + "/", params={"token": self.app.token})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(s.get(self.base + "/api/overview").status_code, 200)
        # wrong token stays locked
        r2 = requests.get(self.base + "/", params={"token": "wrong"})
        self.assertEqual(r2.status_code, 403)
        self.assertNotIn("urn_DEMO", r.text)
        # static JS is served but no secrets inside
        js = s.get(self.base + "/static/app.js")
        self.assertEqual(js.status_code, 200)
        self.assertNotIn("urn_DEMO", js.text)

    def test_cross_origin_post_rejected(self):
        s = requests.Session()
        s.get(self.base + "/", params={"token": self.app.token})
        r = s.post(self.base + "/api/jobs", json={"action": "retest", "params": {}}, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        # same-origin allowed
        r = s.post(self.base + "/api/jobs", json={"action": "retest", "params": {}}, headers={"Origin": self.base})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["job"]["id"].startswith("job-"))

    def test_keys_never_echoed_by_overview_and_import_works(self):
        s = requests.Session()
        s.get(self.base + "/", params={"token": self.app.token})
        r = s.post(self.base + "/api/keys/import", json={"text": "newacct: urn_TESTSECRET123456\n"}, headers={"Origin": self.base})
        self.assertEqual(r.status_code, 200)
        body = r.text
        self.assertNotIn("urn_TESTSECRET123456", body)
        ov = s.get(self.base + "/api/overview")
        self.assertNotIn("urn_TESTSECRET123456", ov.text)
        self.assertIn("newacct", ov.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
