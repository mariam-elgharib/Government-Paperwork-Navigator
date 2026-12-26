# Phase 4 Clean-Environment Verification Report

- **Verified At (UTC):** `2026-12-18T18:24:03.481902+00:00`
- **Overall Verification Result:** **`PASS`**

## 1. Mandatory Gate Assertions

| Gate | Result |
| :--- | :---: |
| `all_7_services_healthy` | **PASS** |
| `sessions_ge_300` | **PASS** |
| `postgres_persisted_ge_300_runs` | **PASS** |
| `at_least_3_alerts_firing` | **PASS** |
| `tempo_contains_agent_tool_llm_spans` | **PASS** |
| `loki_ingested_redacted_logs` | **PASS** |
| `grafana_dashboard_live_data` | **PASS** |
| `drift_detected_live` | **PASS** |

## 2. Clean-Environment Docker Services (`docker compose ps`)

| Service | Container | State | Health |
| :--- | :--- | :--- | :---: |
| `fastapi` | `egypt_navigator_api` | running | **healthy** |
| `grafana` | `egypt_navigator_grafana` | running | **healthy** |
| `loki` | `egypt_navigator_loki` | running | **healthy** |
| `postgres` | `egypt_navigator_pg` | running | **healthy** |
| `prometheus` | `egypt_navigator_prometheus` | running | **healthy** |
| `tempo` | `egypt_navigator_tempo` | running | **healthy** |
| `streamlit` | `egypt_navigator_ui` | running | **healthy** |

## 3. Traffic Simulator Execution (320 Distinct Sessions)

- **Sessions Executed:** `350` (`350` distinct users)
- **Total HTTP Requests:** `444` (`{'200': 408, '503': 18, '504': 18}`)
- **Elapsed Time:** `68.65s` (avg `781.42 ms/session`)

| Scenario / Fault Category | Sessions |
| :--- | ---: |
| `arabic_and_english_docs` | 28 |
| `db_error` | 18 |
| `human_approval_and_rejection` | 20 |
| `interrupted_workflow` | 21 |
| `malformed_pdf` | 21 |
| `missing_and_expired_docs` | 35 |
| `normal_registration` | 108 |
| `poisoned_document` | 21 |
| `portal_rejection` | 21 |
| `prompt_injection` | 21 |
| `retrieval_failure` | 18 |
| `tool_timeout` | 18 |

## 4. Persisted PostgreSQL 16 Row Counts

| Table | Live Row Count |
| :--- | ---: |
| `agent_messages` | 2704 |
| `approval_requests` | 155 |
| `business_cases` | 284 |
| `execution_logs` | 1326 |
| `memory_entries` | 1361 |
| `notifications` | 187 |
| `prompt_versions` | 0 |
| `reflexion_lessons` | 0 |
| `simulated_applications` | 32 |
| `uploaded_documents` | 337 |
| `user_profiles` | 314 |
| `workflow_checkpoints` | 1674 |
| `workflow_runs` | 316 |

## 5. Prometheus Live Firing Alerts (`4` Firing)

| Alert Name | State | Severity | Live Value |
| :--- | :---: | :---: | ---: |
| `PromptInjectionDetected` | **firing** | `critical` | `4.22565e+01` |
| `HighToolErrorRate` | **firing** | `warning` | `3.916247916666667e+01` |
| `DataOrLatencyDriftDetected` | **firing** | `warning` | `1e+00` |
| `PortalRejectionSpike` | **firing** | `warning` | `2.1203466666666667e+01` |

## 6. Tempo Traces, Loki Logs & Grafana Live Data

- **Tempo Traces (sample limit=50):** `50` traces | **PII Leak:** `False`
  - **Agent Spans:** `agent.ComplianceSecurityAgent, agent.DocumentVerificationAgent, agent.MainOrchestrator.run_case, agent.PlanningAgent, agent.ResearchAgent`
  - **Tool Spans:** `tool.application_checklist_generator, tool.document_requirement_checker, tool.notification_simulator, tool.ocr_document_reader, tool.official_document_search, tool.pdf_document_extractor, tool.procedural_dependency_planner, tool.simulated_government_portal, tool.user_case_database`
  - **LLM Spans:** `llm.generate`
- **Loki Structured Logs:** `22` streams, `500` lines (limit=500) | **PII Leak:** `False`
- **Grafana Dashboard:** `Egyptian Paperwork Navigator — Observability Overview` (`uid=egypt-nav-overview`, `10` panels) | **Live Grafana PromQL Proxy Query (`sum(navigator_agent_executions_total)`):** `1601.0`
