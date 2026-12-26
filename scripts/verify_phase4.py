"""Phase 4 Reproducible Clean-Environment Verification & Report Exporter.

Queries the live Docker Compose stack (PostgreSQL, FastAPI, Streamlit, Prometheus,
Grafana, Tempo, Loki) after a fresh `docker compose down -v && docker compose up`
and 320-session simulator run, asserts every mandatory P0 criterion, and exports
JSON + Markdown verification reports.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
JSON_OUT = ROOT / "data" / "eval" / "phase4_verification_report.json"
MD_OUT = ROOT / "docs" / "PHASE4_VERIFICATION_REPORT.md"


def _docker_bin() -> str:
    candidate = r"C:\Users\HP\AppData\Local\Programs\DockerDesktop\resources\bin\docker.exe"
    if Path(candidate).exists():
        return candidate
    return "docker"


def check_docker_services() -> list[dict[str, str]]:
    proc = subprocess.run(
        [_docker_bin(), "compose", "ps", "--format", "json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    rows: list[dict[str, str]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        rows.append(
            {
                "service": obj.get("Service", ""),
                "name": obj.get("Name", ""),
                "state": obj.get("State", ""),
                "health": obj.get("Health", ""),
            }
        )
    return rows


def check_postgres_counts() -> dict[str, int]:
    sql = (
        "SELECT tablename || '=' || "
        "(xpath('/row/cnt/text()', query_to_xml(format('SELECT count(*) AS cnt FROM %I.%I', schemaname, tablename), false, true, '')))[1]::text "
        "FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename;"
    )
    proc = subprocess.run(
        [_docker_bin(), "exec", "egypt_navigator_pg", "psql", "-U", "postgres", "-d", "egypt_navigator", "-tAc", sql],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    counts: dict[str, int] = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            k, v = line.strip().split("=", 1)
            counts[k] = int(v)
    return counts


def run_verification() -> dict[str, Any]:
    api = "http://127.0.0.1:8000"
    ui = "http://127.0.0.1:8501"
    prom = "http://127.0.0.1:9090"
    tempo = "http://127.0.0.1:3200"
    loki = "http://127.0.0.1:3100"
    grafana = "http://127.0.0.1:3000"
    gf_user = os.getenv("GF_SECURITY_ADMIN_USER", "admin")
    gf_pass = os.getenv("GF_SECURITY_ADMIN_PASSWORD", "local_dev_grafana_password")

    c = httpx.Client(timeout=20.0)

    # 1. Docker Compose service health
    services = check_docker_services()
    all_healthy = len(services) >= 7 and all(s["health"] == "healthy" for s in services)

    # 2. HTTP live probes
    endpoints = {
        "fastapi": f"{api}/health",
        "streamlit": f"{ui}/_stcore/health",
        "prometheus": f"{prom}/-/healthy",
        "grafana": f"{grafana}/api/health",
        "tempo": f"{tempo}/ready",
        "loki": f"{loki}/ready",
    }
    http_health: dict[str, int] = {}
    for name, url in endpoints.items():
        http_health[name] = c.get(url).status_code

    # 3. Load simulator report & verify PostgreSQL live counts
    sim_report_path = ROOT / "data" / "eval" / "traffic_sim_report.json"
    sim_report = json.loads(sim_report_path.read_text(encoding="utf-8"))
    pg_counts = check_postgres_counts()

    # 4. Prometheus targets, key metrics, and firing alerts
    targets = [
        {"job": t["labels"].get("job"), "health": t["health"]}
        for t in c.get(f"{prom}/api/v1/targets").json()["data"]["activeTargets"]
    ]
    prom_queries = [
        "sum(navigator_http_requests_total)",
        "sum(navigator_agent_executions_total)",
        "sum(navigator_tool_calls_total)",
        'sum(navigator_tool_calls_total{status="error"})',
        "sum(navigator_security_events_total)",
        "sum(navigator_portal_submissions_total)",
        "sum(navigator_approvals_total)",
        "max(navigator_drift_psi_score)",
    ]
    prom_metrics: dict[str, float] = {}
    for q in prom_queries:
        res = c.get(f"{prom}/api/v1/query", params={"query": q}).json()["data"]["result"]
        prom_metrics[q] = round(float(res[0]["value"][1]), 4) if res else 0.0

    raw_alerts = c.get(f"{prom}/api/v1/alerts").json()["data"]["alerts"]
    firing_alerts = [
        {
            "alertname": a["labels"]["alertname"],
            "state": a["state"],
            "severity": a["labels"].get("severity"),
            "value": a.get("value"),
            "summary": a.get("annotations", {}).get("summary", ""),
        }
        for a in raw_alerts
        if a["state"] == "firing"
    ]

    # 5. Tempo traces + verify agent, tool, and LLM spans + zero PII leakage
    t_traces = c.get(f"{tempo}/api/search", params={"limit": 50}).json().get("traces", [])
    span_names: set[str] = set()
    pii_in_tempo = False
    for tr in t_traces[:12]:
        detail = c.get(f"{tempo}/api/traces/{tr['traceID']}").json()
        raw = json.dumps(detail)
        if "29504120102345" in raw:
            pii_in_tempo = True
        for batch in detail.get("batches", []):
            for ss in batch.get("scopeSpans", []):
                for sp in ss.get("spans", []):
                    span_names.add(sp.get("name", ""))

    agent_spans = sorted(s for s in span_names if s.startswith("agent."))
    tool_spans = sorted(s for s in span_names if s.startswith("tool."))
    llm_spans = sorted(s for s in span_names if s.startswith("llm."))

    # 6. Loki logs + zero PII leakage
    now_ns = time.time_ns()
    start_ns = now_ns - 20 * 60 * 1_000_000_000
    l_streams = (
        c.get(
            f"{loki}/loki/api/v1/query_range",
            params={
                "query": '{service="egypt-paperwork-navigator"}',
                "start": str(start_ns),
                "end": str(now_ns),
                "limit": 500,
            },
        )
        .json()
        .get("data", {})
        .get("result", [])
    )
    loki_lines = sum(len(s.get("values", [])) for s in l_streams)
    loki_raw = json.dumps(l_streams)
    pii_in_loki = "29504120102345" in loki_raw

    # 7. Grafana dashboard & live datasource proxy query check (proves dashboard shows real data!)
    g_dash = c.get(
        f"{grafana}/api/dashboards/uid/egypt-nav-overview", auth=(gf_user, gf_pass)
    ).json()
    dash_title = g_dash.get("dashboard", {}).get("title", "")
    panel_count = len(g_dash.get("dashboard", {}).get("panels", []))

    # Execute a live PromQL query THROUGH Grafana's /api/ds/query endpoint
    g_query = c.post(
        f"{grafana}/api/ds/query",
        auth=(gf_user, gf_pass),
        json={
            "from": "now-30m",
            "to": "now",
            "queries": [
                {
                    "refId": "A",
                    "datasource": {"type": "prometheus", "uid": "prometheus"},
                    "expr": "sum(navigator_agent_executions_total)",
                    "instant": True,
                }
            ],
        },
    ).json()
    gf_frames = g_query.get("results", {}).get("A", {}).get("frames", [])
    gf_live_agent_total = 0.0
    if gf_frames:
        vals = gf_frames[0].get("data", {}).get("values", [])
        if len(vals) >= 2 and vals[1]:
            gf_live_agent_total = float(vals[1][-1])

    # Check all Phase 4 assertions
    checks = {
        "all_7_services_healthy": all_healthy and all(v == 200 for v in http_health.values()),
        "sessions_ge_300": sim_report["total_sessions_executed"] >= 300 and sim_report["distinct_users"] >= 300,
        "postgres_persisted_ge_300_runs": pg_counts.get("workflow_runs", 0) >= 300,
        "at_least_3_alerts_firing": len(firing_alerts) >= 3,
        "tempo_contains_agent_tool_llm_spans": bool(agent_spans) and bool(tool_spans) and bool(llm_spans),
        "loki_ingested_redacted_logs": loki_lines >= 100 and not pii_in_loki and not pii_in_tempo,
        "grafana_dashboard_live_data": panel_count >= 10 and gf_live_agent_total > 0,
        "drift_detected_live": bool(sim_report.get("drift_after_simulation", {}).get("any_drift_detected")),
    }
    overall_passed = all(checks.values())

    report = {
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "overall_passed": overall_passed,
        "checks": checks,
        "docker_services": services,
        "http_health": http_health,
        "simulator_summary": {
            "total_sessions_executed": sim_report["total_sessions_executed"],
            "distinct_users": sim_report["distinct_users"],
            "total_http_requests": sim_report["total_http_requests"],
            "elapsed_seconds": sim_report["elapsed_seconds"],
            "avg_session_duration_ms": sim_report["avg_session_duration_ms"],
            "categories": sim_report["categories"],
            "http_status_codes": sim_report["http_status_codes"],
        },
        "postgresql_row_counts": pg_counts,
        "prometheus": {
            "targets": targets,
            "metrics": prom_metrics,
            "firing_alerts_count": len(firing_alerts),
            "firing_alerts": firing_alerts,
        },
        "tempo": {
            "traces_returned_sample": len(t_traces),
            "agent_spans": agent_spans,
            "tool_spans": tool_spans,
            "llm_spans": llm_spans,
            "pii_leak_detected": pii_in_tempo,
        },
        "loki": {
            "streams": len(l_streams),
            "log_lines_sample": loki_lines,
            "pii_leak_detected": pii_in_loki,
        },
        "grafana": {
            "dashboard_uid": "egypt-nav-overview",
            "dashboard_title": dash_title,
            "panel_count": panel_count,
            "live_proxy_query_agent_executions": gf_live_agent_total,
        },
    }
    return report


def export_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 4 Clean-Environment Verification Report",
        "",
        f"- **Verified At (UTC):** `{report['verified_at_utc']}`",
        f"- **Overall Verification Result:** **`{'PASS' if report['overall_passed'] else 'FAIL'}`**",
        "",
        "## 1. Mandatory Gate Assertions",
        "",
        "| Gate | Result |",
        "| :--- | :---: |",
    ]
    for k, v in report["checks"].items():
        lines.append(f"| `{k}` | **{'PASS' if v else 'FAIL'}** |")

    lines.extend(
        [
            "",
            "## 2. Clean-Environment Docker Services (`docker compose ps`)",
            "",
            "| Service | Container | State | Health |",
            "| :--- | :--- | :--- | :---: |",
        ]
    )
    for s in report["docker_services"]:
        lines.append(f"| `{s['service']}` | `{s['name']}` | {s['state']} | **{s['health']}** |")

    sim = report["simulator_summary"]
    lines.extend(
        [
            "",
            "## 3. Traffic Simulator Execution (320 Distinct Sessions)",
            "",
            f"- **Sessions Executed:** `{sim['total_sessions_executed']}` (`{sim['distinct_users']}` distinct users)",
            f"- **Total HTTP Requests:** `{sim['total_http_requests']}` (`{sim['http_status_codes']}`)",
            f"- **Elapsed Time:** `{sim['elapsed_seconds']}s` (avg `{sim['avg_session_duration_ms']} ms/session`)",
            "",
            "| Scenario / Fault Category | Sessions |",
            "| :--- | ---: |",
        ]
    )
    for cat, cnt in sim["categories"].items():
        lines.append(f"| `{cat}` | {cnt} |")

    lines.extend(
        [
            "",
            "## 4. Persisted PostgreSQL 16 Row Counts",
            "",
            "| Table | Live Row Count |",
            "| :--- | ---: |",
        ]
    )
    for tbl, cnt in report["postgresql_row_counts"].items():
        lines.append(f"| `{tbl}` | {cnt} |")

    prom = report["prometheus"]
    lines.extend(
        [
            "",
            f"## 5. Prometheus Live Firing Alerts (`{prom['firing_alerts_count']}` Firing)",
            "",
            "| Alert Name | State | Severity | Live Value |",
            "| :--- | :---: | :---: | ---: |",
        ]
    )
    for a in prom["firing_alerts"]:
        lines.append(
            f"| `{a['alertname']}` | **{a['state']}** | `{a['severity']}` | `{a['value']}` |"
        )

    tempo = report["tempo"]
    loki = report["loki"]
    gf = report["grafana"]
    lines.extend(
        [
            "",
            "## 6. Tempo Traces, Loki Logs & Grafana Live Data",
            "",
            f"- **Tempo Traces (sample limit=50):** `{tempo['traces_returned_sample']}` traces | **PII Leak:** `{tempo['pii_leak_detected']}`",
            f"  - **Agent Spans:** `{', '.join(tempo['agent_spans'])}`",
            f"  - **Tool Spans:** `{', '.join(tempo['tool_spans'])}`",
            f"  - **LLM Spans:** `{', '.join(tempo['llm_spans'])}`",
            f"- **Loki Structured Logs:** `{loki['streams']}` streams, `{loki['log_lines_sample']}` lines (limit=500) | **PII Leak:** `{loki['pii_leak_detected']}`",
            f"- **Grafana Dashboard:** `{gf['dashboard_title']}` (`uid={gf['dashboard_uid']}`, `{gf['panel_count']}` panels) | **Live Grafana PromQL Proxy Query (`sum(navigator_agent_executions_total)`):** `{gf['live_proxy_query_agent_executions']}`",
            "",
        ]
    )
    return "\n".join(lines)


if __name__ == "__main__":
    rep = run_verification()
    JSON_OUT.parent.mkdir(parents=True, exist_ok=True)
    MD_OUT.parent.mkdir(parents=True, exist_ok=True)
    JSON_OUT.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    MD_OUT.write_text(export_markdown(rep), encoding="utf-8")
    print(json.dumps({"overall_passed": rep["overall_passed"], "checks": rep["checks"], "firing_alerts": [a["alertname"] for a in rep["prometheus"]["firing_alerts"]]}, indent=2))
    if not rep["overall_passed"]:
        sys.exit(1)
