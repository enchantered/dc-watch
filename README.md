# dc-watch

A zero-dependency, local-first Apache-2.0 Python 3.11+ CLI and stdio MCP server for L1 Data Center Operations, NOC, and Infrastructure Administrators. It triages server thermal/power/PSU/GPU telemetry (Redfish/IPMI-style JSONL), detects CMDB/asset drift (NetBox-style exports), maps faults to deterministic L1/L2 escalation runbooks, and logs incidents in SQLite WAL with OpenTelemetry JSONL output.

## Why It Exists

L1 Data Center Administrators spend shifts scanning rack telemetry, confirming PSU/fan redundancy, checking whether an unexpected host matches the CMDB (e.g., NetBox/GLPI), and deciding whether to handle a ticket locally or escalate to L2/facilities. `dc-watch` packages those checks into one fast, auditable command usable by both shift engineers and AI ops assistants via MCP.

## Architecture

```mermaid
flowchart LR
    A["Redfish / IPMI Telemetry JSONL"] --> B["Health Triage Engine (Thermal, PSU, Fan, GPU VRAM)"]
    C["NetBox-Style Asset CSV/JSONL"] --> D["CMDB Drift Checker (Missing / Extra / Rack Mismatch)"]
    B --> E["L1 / L2 Escalation Mapper + Runbook"]
    D --> E
    E --> F["SQLite WAL Incident Log"]
    E --> G["ASCII Rack Summary (Human Shift Handover)"]
    E --> H["stdio MCP Server (Agent Ops Tools)"]
    F --> I["OpenTelemetry JSONL Export"]
```

## Quick Start (1-Command Demo)

```bash
python3 -m dc_watch demo
```

## Sample Terminal Output

```text
=== dc-watch: L1 Data Center Ops Shift Triage Demo ===
HOST          RACK   TEMP_C  PSU     VRAM%  ACTION         RUNBOOK
------------------------------------------------------------------------------------
srv-r01-u04   R01    42      ok      61%    HEALTHY        none
srv-r02-u08   R02    84      ok      93%    L2_ESCALATE    Check airflow/fans, capture nvidia-smi + dmesg
srv-r03-u12   R03    91      degrad  45%    CRITICAL_PAGE  Verify A/B PDU feed, page facilities immediately

CMDB Drift: missing=1 extra=1 mismatch=0
  - MISSING  srv-r04-u02 (expected rack=R04 status=active)
  - EXTRA    srv-r09-u01 (observed rack=R09 status=online)
```

## CLI Usage

```bash
# Triage server telemetry JSONL and optionally log to SQLite / emit OpenTelemetry JSONL
python3 -m dc_watch triage telemetry.jsonl --db dc_watch.db --otel

# Compare expected CMDB assets against live observed hosts
python3 -m dc_watch drift expected_cmdb.json observed_hosts.json

# Start stdio MCP JSON-RPC server (tools: triage_host, check_cmdb_drift)
python3 -m dc_watch mcp
```

## Run Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

Apache-2.0
