"""Unit tests for dc-watch (stdlib unittest, zero network calls)."""

from __future__ import annotations

import json
import unittest

from dc_watch.__main__ import _demo_data, _handle_mcp_request
from dc_watch.core import IncidentStore, check_cmdb_drift, to_otel_jsonl, triage_host


class DcWatchTests(unittest.TestCase):
    def test_triage_thresholds_and_actions(self) -> None:
        self.assertEqual(triage_host({"host": "h1", "temp_c": 40, "psu_status": "ok", "vram_pct": 50})["action"], "HEALTHY")
        self.assertEqual(triage_host({"host": "h2", "temp_c": 72, "psu_status": "ok", "vram_pct": 50})["action"], "L1_WATCH")
        l2 = triage_host({"host": "h3", "temp_c": 82, "psu_status": "ok", "vram_pct": 94})
        self.assertEqual(l2["action"], "L2_ESCALATE")
        self.assertIn("vram_94pct", l2["reasons"])
        crit = triage_host({"host": "h4", "temp_c": 90, "psu_status": "degraded"})
        self.assertEqual(crit["action"], "CRITICAL_PAGE")
        self.assertIn("psu_degraded", crit["reasons"])

    def test_cmdb_drift_detection(self) -> None:
        _, exp, obs = _demo_data()
        obs.append({"host": "srv-r02-u08", "rack": "R07"})
        # Overwrite rack mismatch test cleanly
        exp2 = [{"host": "a", "rack": "R01"}, {"host": "b", "rack": "R02"}]
        obs2 = [{"host": "a", "rack": "R05"}, {"host": "c", "rack": "R03"}]
        drift = check_cmdb_drift(exp2, obs2)
        self.assertFalse(drift["ok"])
        self.assertEqual(drift["missing_count"], 1)
        self.assertEqual(drift["extra_count"], 1)
        self.assertEqual(drift["mismatch_count"], 1)

        ok_drift = check_cmdb_drift(exp[:2], obs[:2])
        self.assertTrue(ok_drift["ok"])

    def test_incident_store_and_otel_export(self) -> None:
        samples, _, _ = _demo_data()
        verdicts = [triage_host(s) for s in samples]
        store = IncidentStore(":memory:")
        try:
            for v in verdicts:
                store.record(v)
            cnt = store.conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0]
            self.assertEqual(cnt, 2)  # HEALTHY excluded
        finally:
            store.close()
        otel = to_otel_jsonl(verdicts)
        self.assertEqual(len(otel.splitlines()), 3)

    def test_mcp_tools(self) -> None:
        tl = _handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual([t["name"] for t in tl["result"]["tools"]], ["triage_host", "check_cmdb_drift"])
        tc = _handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "triage_host", "arguments": {"sample": {"host": "n1", "temp_c": 91}}},
            }
        )
        payload = json.loads(tc["result"]["content"][0]["text"])
        self.assertEqual(payload["action"], "CRITICAL_PAGE")


if __name__ == "__main__":
    unittest.main()
