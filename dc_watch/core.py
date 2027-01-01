"""Core Redfish/IPMI-style telemetry triage, NetBox-style CMDB drift, and SQLite incident ledger."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


def triage_host(sample: dict[str, Any]) -> dict[str, Any]:
    """Classify a single server/rack telemetry sample into L1/L2/CRITICAL actions."""
    host = str(sample.get("host", "unknown"))
    rack = str(sample.get("rack", "UNK"))
    temp_c = float(sample.get("temp_c", 0.0))
    psu = str(sample.get("psu_status", "ok")).lower()
    fan = str(sample.get("fan_status", "ok")).lower()
    vram_pct = float(sample.get("vram_pct", 0.0))
    disk_smart = str(sample.get("disk_smart", "ok")).lower()
    nic_up = bool(sample.get("nic_up", True))

    reasons: list[str] = []
    action = "HEALTHY"
    runbook = "none"

    if temp_c >= 88 or psu in ("failed", "degraded", "lost_redundancy"):
        action = "CRITICAL_PAGE"
        if temp_c >= 88:
            reasons.append(f"overtemp_{temp_c:.0f}C")
        if psu in ("failed", "degraded", "lost_redundancy"):
            reasons.append(f"psu_{psu}")
        runbook = "Verify A/B PDU feed, confirm rack intake temp, page facilities immediately"
    elif not nic_up or disk_smart in ("fail", "warn", "degraded") or temp_c >= 78 or fan != "ok" or vram_pct >= 92:
        action = "L2_ESCALATE"
        if not nic_up:
            reasons.append("nic_down")
        if disk_smart != "ok":
            reasons.append(f"disk_{disk_smart}")
        if temp_c >= 78:
            reasons.append(f"high_temp_{temp_c:.0f}C")
        if fan != "ok":
            reasons.append(f"fan_{fan}")
        if vram_pct >= 92:
            reasons.append(f"vram_{vram_pct:.0f}pct")
        runbook = "Check airflow/fans and link lights, capture IPMI SEL + dmesg, escalate to L2"
    elif vram_pct >= 85 or temp_c >= 70:
        action = "L1_WATCH"
        reasons.append("approaching_threshold")
        runbook = "Log in shift handover, re-check trend in 15 min before escalating"

    return {
        "host": host,
        "rack": rack,
        "temp_c": temp_c,
        "psu_status": psu,
        "fan_status": fan,
        "vram_pct": vram_pct,
        "disk_smart": disk_smart,
        "nic_up": nic_up,
        "action": action,
        "reasons": reasons,
        "runbook": runbook,
        "timestamp": str(sample.get("timestamp", "")),
    }


def check_cmdb_drift(
    expected_assets: list[dict[str, Any]],
    observed_hosts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare expected CMDB records (e.g. NetBox export) against live observed hosts."""
    exp_map = {str(a["host"]): a for a in expected_assets if a.get("host")}
    obs_map = {str(h["host"]): h for h in observed_hosts if h.get("host")}

    missing: list[dict[str, Any]] = []
    extra: list[dict[str, Any]] = []
    mismatch: list[dict[str, Any]] = []

    for host, asset in sorted(exp_map.items()):
        if host not in obs_map:
            missing.append({"host": host, "expected_rack": asset.get("rack", ""), "expected_status": asset.get("status", "active")})
        else:
            exp_rack = str(asset.get("rack", ""))
            obs_rack = str(obs_map[host].get("rack", ""))
            if exp_rack and obs_rack and exp_rack != obs_rack:
                mismatch.append({"host": host, "expected_rack": exp_rack, "observed_rack": obs_rack})

    for host, obs in sorted(obs_map.items()):
        if host not in exp_map:
            extra.append({"host": host, "observed_rack": obs.get("rack", ""), "observed_status": obs.get("status", "online")})

    return {
        "ok": not (missing or extra or mismatch),
        "missing_count": len(missing),
        "extra_count": len(extra),
        "mismatch_count": len(mismatch),
        "missing": missing,
        "extra": extra,
        "mismatch": mismatch,
    }


class IncidentStore:
    """SQLite WAL incident log for shift handover and OpenTelemetry export."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.conn = sqlite3.connect(str(db_path), timeout=15.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                host TEXT NOT NULL,
                rack TEXT NOT NULL,
                action TEXT NOT NULL,
                reasons_json TEXT NOT NULL,
                runbook TEXT NOT NULL,
                temp_c REAL NOT NULL,
                vram_pct REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """
        )
        self.conn.commit()

    def record(self, verdict: dict[str, Any]) -> None:
        if verdict.get("action") == "HEALTHY":
            return
        self.conn.execute(
            """
            INSERT INTO incidents (host, rack, action, reasons_json, runbook, temp_c, vram_pct)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                verdict["host"],
                verdict["rack"],
                verdict["action"],
                json.dumps(verdict["reasons"]),
                verdict["runbook"],
                float(verdict["temp_c"]),
                float(verdict["vram_pct"]),
            ),
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()


def to_otel_jsonl(verdicts: list[dict[str, Any]]) -> str:
    """Render DC ops triage verdicts as OpenTelemetry-compatible JSONL."""
    sev_map = {"CRITICAL_PAGE": "ERROR", "L2_ESCALATE": "WARN", "L1_WATCH": "INFO", "HEALTHY": "DEBUG"}
    lines: list[str] = []
    for v in verdicts:
        rec = {
            "timestamp": v.get("timestamp", ""),
            "severityText": sev_map.get(v["action"], "INFO"),
            "body": f"{v['action']}:{v['host']}",
            "attributes": {
                "host.name": v["host"],
                "rack.id": v["rack"],
                "dc.temp_c": v["temp_c"],
                "dc.psu_status": v["psu_status"],
                "dc.vram_pct": v["vram_pct"],
                "dc.reasons": v["reasons"],
            },
        }
        lines.append(json.dumps(rec, sort_keys=True))
    return "\n".join(lines)
