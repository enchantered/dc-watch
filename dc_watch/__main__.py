"""CLI and stdio MCP JSON-RPC entrypoint for dc-watch."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .core import IncidentStore, check_cmdb_drift, to_otel_jsonl, triage_host


def _demo_data() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    samples = [
        {"host": "srv-r01-u04", "rack": "R01", "temp_c": 42, "psu_status": "ok", "fan_status": "ok", "vram_pct": 61, "timestamp": "2027-01-01T03:00:00Z"},
        {"host": "srv-r02-u08", "rack": "R02", "temp_c": 84, "psu_status": "ok", "fan_status": "ok", "vram_pct": 93, "timestamp": "2027-01-01T03:01:00Z"},
        {"host": "srv-r03-u12", "rack": "R03", "temp_c": 91, "psu_status": "degraded", "fan_status": "ok", "vram_pct": 45, "timestamp": "2027-01-01T03:02:00Z"},
    ]
    expected = [
        {"host": "srv-r01-u04", "rack": "R01", "status": "active"},
        {"host": "srv-r02-u08", "rack": "R02", "status": "active"},
        {"host": "srv-r03-u12", "rack": "R03", "status": "active"},
        {"host": "srv-r04-u02", "rack": "R04", "status": "active"},
    ]
    observed = [
        {"host": "srv-r01-u04", "rack": "R01", "status": "online"},
        {"host": "srv-r02-u08", "rack": "R02", "status": "online"},
        {"host": "srv-r03-u12", "rack": "R03", "status": "online"},
        {"host": "srv-r09-u01", "rack": "R09", "status": "online"},
    ]
    return samples, expected, observed


def _run_demo() -> int:
    samples, expected, observed = _demo_data()
    verdicts = [triage_host(s) for s in samples]
    store = IncidentStore(":memory:")
    try:
        for v in verdicts:
            store.record(v)
    finally:
        store.close()
    drift = check_cmdb_drift(expected, observed)

    print("=== dc-watch: L1 Data Center Ops Shift Triage Demo ===")
    print(f"{'HOST':<14} {'RACK':<6} {'TEMP_C':<7} {'PSU':<8} {'VRAM%':<6} {'ACTION':<14} RUNBOOK")
    print("-" * 88)
    for v in verdicts:
        psu = v["psu_status"][:6]
        print(f"{v['host']:<14} {v['rack']:<6} {v['temp_c']:<7.0f} {psu:<8} {v['vram_pct']:<5.0f}% {v['action']:<14} {v['runbook']}")
    print()
    print(f"CMDB Drift: missing={drift['missing_count']} extra={drift['extra_count']} mismatch={drift['mismatch_count']}")
    for m in drift["missing"]:
        print(f"  - MISSING  {m['host']} (expected rack={m['expected_rack']} status={m['expected_status']})")
    for e in drift["extra"]:
        print(f"  - EXTRA    {e['host']} (observed rack={e['observed_rack']} status={e['observed_status']})")
    return 0


def _handle_mcp_request(req: dict[str, Any]) -> dict[str, Any] | None:
    method = req.get("method")
    req_id = req.get("id")
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "dc-watch", "version": "0.1.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "triage_host",
                        "description": "Triage a server/rack telemetry sample into HEALTHY/L1_WATCH/L2_ESCALATE/CRITICAL_PAGE.",
                        "inputSchema": {"type": "object", "properties": {"sample": {"type": "object"}}, "required": ["sample"]},
                    },
                    {
                        "name": "check_cmdb_drift",
                        "description": "Diff expected CMDB assets against live observed hosts.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"expected": {"type": "array"}, "observed": {"type": "array"}},
                            "required": ["expected", "observed"],
                        },
                    },
                ]
            },
        }
    if method == "tools/call":
        params = req.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "triage_host":
            out = triage_host(args.get("sample") or {})
        elif name == "check_cmdb_drift":
            out = check_cmdb_drift(args.get("expected") or [], args.get("observed") or [])
        else:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}
        return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(out)}]}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _run_mcp() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        resp = _handle_mcp_request(json.loads(line))
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="dc-watch", description="L1 Data Center Ops telemetry triage & CMDB drift CLI.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo", help="Run the 1-command shift triage demo.")
    sub.add_parser("mcp", help="Run stdio MCP JSON-RPC server.")

    tr = sub.add_parser("triage", help="Triage server telemetry JSONL.")
    tr.add_argument("path")
    tr.add_argument("--db", default="")
    tr.add_argument("--otel", action="store_true")

    dr = sub.add_parser("drift", help="Check CMDB drift between expected and observed JSON files.")
    dr.add_argument("expected")
    dr.add_argument("observed")

    args = p.parse_args(argv)
    if args.cmd == "demo":
        return _run_demo()
    if args.cmd == "mcp":
        return _run_mcp()
    if args.cmd == "drift":
        exp = json.loads(Path(args.expected).read_text(encoding="utf-8"))
        obs = json.loads(Path(args.observed).read_text(encoding="utf-8"))
        res = check_cmdb_drift(exp, obs)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    lines = Path(args.path).read_text(encoding="utf-8").splitlines()
    verdicts = [triage_host(json.loads(ln)) for ln in lines if ln.strip()]
    if args.db:
        store = IncidentStore(args.db)
        try:
            for v in verdicts:
                store.record(v)
        finally:
            store.close()
    print(to_otel_jsonl(verdicts) if args.otel else json.dumps(verdicts, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
