# Egyptian Government Paperwork & Procedures Navigator

A production-instrumented, **five-agent Agentic AI system** for navigating small-business establishment procedures in Egypt (**Sole Proprietorship**, **One-Person Company (OPC)**, and **Limited Liability Company (LLC)**) across **GAFI**, **ITDA**, **ETA** (including Law No. 6 of 2025 & VAT Law 67/2016), **MSMEDA** (Law 152/2020), **Public Shops Law 154/2019**, **Chamber of Commerce**, **NOSI** (Law 148/2019), **Real Estate Publicity (`الشهر العقاري`)**, and **Digital Egypt**.

**Egypt University of Informatics (EUI)** — Faculty of Computing and Information Sciences  
**Course Instructor:** Dr. Mohamed Taher Elreafei  
**Team:** Salma Haitham (`23-101028`) · Mariam Gharib (`23-101093`) · Jana AbdelHafeez (`23-101097`)

> **Core Safety & Transparency Guarantees (Enforced in Code)**
> - **No Live Government Submission Claims:** No live Egyptian government submission API is connected. All portal filings execute inside a clearly labeled backend **`[SIMULATED GOVERNMENT PORTAL]`** (`is_simulated=True`) and require explicit human approval (`human_approved=True`).
> - **No Legal Authenticity Claims:** Automated PDF/OCR verification validates field completeness, expiry dates, and cross-document consistency only (`authenticity_verified=False` always).
> - **No Invented Fees or Deadlines:** Unverified or locally varying governorate/municipal tariffs are explicitly flagged for local office confirmation.
> - **Defense-in-Depth Security & Privacy:** Per-agent least-privilege Tool RBAC (`ScopedToolRegistry`), filesystem sandboxing (`SANDBOX_VIOLATION`), hardened EN/AR prompt-injection quarantine, Docker `cap_drop: [ALL]` + `no-new-privileges:true`, optional `API_AUTH_TOKEN` auth on MCP HTTP, and global PII redaction across PostgreSQL JSON payloads, OpenTelemetry spans, and Loki structured logs.

---

## Table of Contents

1. [One-Command Startup (Docker Compose)](#one-command-startup-docker-compose)
2. [Live Services & URLs](#live-services--urls)
3. [Interactive 6-Tab Streamlit GUI](#interactive-6-tab-streamlit-gui)
4. [Multi-Agent Architecture, Tools & MCP Server](#multi-agent-architecture-tools--mcp-server)
5. [Security, Privacy & Compliance Controls](#security-privacy--compliance-controls)
6. [Observability, Drift Detection & Alerting](#observability-drift-detection--alerting)
7. [Verified Evaluation, Ablation & Benchmark Results](#verified-evaluation-ablation--benchmark-results)
8. [Local Development & Testing](#local-development--testing)
9. [Repository Structure & Documentation Artifacts](#repository-structure--documentation-artifacts)

---

## One-Command Startup (Docker Compose)

### Prerequisites
- [Docker Desktop](https://www.docker.com/products/docker-desktop/) running locally.

### Steps
1. **Configure `.env`** (copy `.env.example` to `.env` if needed — pre-configured for local development with no paid API key required; optional `GEMINI_API_KEY` or `OPENAI_API_KEY` can be added at any time):
   ```powershell
   Copy-Item .env.example .env
   ```
2. **Start the entire 8-service core stack** (PostgreSQL 16, FastAPI with Tesseract `eng+ara`, Streamlit 6-Tab GUI, MCP Server, Prometheus, Grafana, Tempo, Loki):
   ```powershell
   docker compose up -d --build --wait
   ```
3. **Run the 350-session Traffic Simulator** (12 normal & fault-injected categories feeding live PostgreSQL + Prometheus/Grafana/Tempo/Loki):
   ```powershell
   docker compose --profile simulator run --rm traffic-simulator
   ```
4. **Stop the stack when finished:**
   ```powershell
   docker compose down
   ```

---

## Live Services & URLs

| Service | URL | Notes |
|---|---|---|
| **Streamlit Dashboard (6 Tabs + Chat)** | `http://localhost:8501` | Interactive chat, roadmap tracker, PDF/OCR verifier, HITL queue, memory & benchmarks (exports Prometheus metrics on `:8502`) |
| **FastAPI REST API & Swagger Docs** | `http://localhost:8000/docs` | 21 REST routes + `/health`, `/metrics`, `/observability/drift`, `/experiments/ab-shadow` |
| **MCP Server (Streamable HTTP & stdio)** | `http://localhost:8001/mcp` | Exposes all 10 typed tools, 18 official KB resources & 2 grounded prompts (`/health`, `/metrics`, optional `API_AUTH_TOKEN`) |
| **Grafana Dashboards** | `http://localhost:3000` | Auto-provisioned 10-panel dashboard (`egypt-nav-overview`); credentials in `.env` (`GF_SECURITY_ADMIN_USER` / `GF_SECURITY_ADMIN_PASSWORD`) |
| **Prometheus & Live Alerts** | `http://localhost:9090/alerts` | Scrapes FastAPI (`:8000`), Streamlit (`:8502`), and MCP (`:8001`); 4 active alert rules |
| **Grafana Tempo (Distributed Traces)** | `http://localhost:3200` | OTLP/HTTP traces across all 5 agents, 10 tools & LLM calls (queried via Grafana Explore) |
| **Grafana Loki (Structured Logs)** | `http://localhost:3100` | PII-redacted JSON logs correlated with `trace_id` & `span_id` (queried via Grafana Explore) |

---

## Interactive 6-Tab Streamlit GUI

The Streamlit interface (`src/egypt_navigator/ui/streamlit_app.py`) provides **per-user PostgreSQL isolation** via the sidebar `Active User ID` (default `USER`), live DB/LLM/policy telemetry, and six focused workflow tabs:

1. **Tab 1 — `1. Chat Navigator`**
   - **Explicit Autonomy Mode Cards:** Switch between **ℹ️ Advice Mode** (`advice_only` — grounded research Q&A with numbered multi-step overviews without creating/modifying cases or saving uploads) and **🗺️ Roadmap & Filing Mode `[RECOMMENDED]`** (`plan_with_approval` — builds/updates personalized cases and pauses for explicit human approval before any simulated portal filing).
   - **Smart Project & Industry Case Naming:** Automatically extracts explicit project/brand/industry names (e.g., `"called Nile Coffee"` → `Nile Coffee (Cairo)`) and prompts casually when a case still has a generic title.
   - **Grounded Transparency & Inline HITL:** Displays collapsible **`Confidence and limits`** (retrieval ranking score disclaimer + items to verify locally), collapsible **`Under the hood: sources & agent state`** (official URLs, retrieval dates, risk level), inline **✅ Approve & Continue / ❌ Reject** buttons, file upload drawer (`pdf`, `png`, `jpg`, `txt` or `[SYNTHETIC]` test docs), clickable quick-reply chips, and graceful error recovery.
2. **Tab 2 — `2. Roadmap & Checklist`**
   - **Top KPI Progress Strip:** Live metrics (`Overall Progress %`, `Completed X / Y`, `Ready Now`, `Blocked`) + progress bar and dynamic replanning alert banner.
   - **Interactive Workflow Cards:** Grouped into **🟢 Ready to Start Now** (with one-click **`✅ Mark Done`** buttons that update PostgreSQL memory and unlock dependent DAG steps), **⏳ Upcoming (Waiting on Dependencies)**, collapsible **✅ Completed Steps**, and collapsible **📊 View Raw Roadmap Table**.
   - **Source-Cited Document Checklist:** Filterable with a **`Show required documents only`** toggle, showing authority, official source document ID, and local fee verification notes.
3. **Tab 3 — `3. Document Verification`**
   - Upload PDFs, plain-text documents, or scanned images (`PNG`/`JPG`) for completeness, expiry-date, PoA clause, Proof of Date (`إثبات تاريخ`), and prompt-injection checks (never claims legal authenticity).
   - Displays a clear **`VALID` / `INVALID`** verdict banner with itemized validation issues, 3 summary KPI metrics (`Status`, `Pages`, `Fields Found`), a clean **Extracted Fields** table, and collapsible raw JSON details. Prompt injections detected here emit `PromptInjectionDetected` Prometheus events and structured Loki logs.
4. **Tab 4 — `4. Human Approval Queue`**
   - Per-user HITL queue showing pending and resolved approval requests (`action_type`, `risk_level`, `compliance_notes`), reviewer note input, **`✅ Approve & Resume`** / **`❌ Reject`** controls, and persisted confirmation banners across reruns.
5. **Tab 5 — `5. PostgreSQL Memory & Trace`**
   - Keyword-searchable view of the active user's isolated PostgreSQL memory entries (category, confidence, verification status, source doc IDs, TTL expiration) plus recent `WorkflowRun` records, structured `AgentMessageRecord` envelopes, and per-component `ExecutionLog` latencies.
6. **Tab 6 — `6. Retrieval & Learning Benchmarks`**
   - One-click live runners and charts for the **36-query Official KB Retrieval Benchmark (`Recall@1/3/5/10`, `MRR`)** and the **Reflexion Learning Cycle (`Before v1` vs. `After v2` on 16 strictly held-out cases)**.

---

## Multi-Agent Architecture, Tools & MCP Server

### Five Specialized Agents + Conversational Layer
1. **Main Orchestrator Agent (`src/egypt_navigator/agents/orchestrator.py`)** — Bilingual EN/AR goal parsing, PostgreSQL memory & active `PromptVersion`/`ReflexionLesson` loading, structured `AgentMessage` delegation, per-stage `WorkflowCheckpoint` recovery (`resume_run()`), `ExecutionGuard` step/loop limits, and HITL approval gating.
2. **Research Agent (`src/egypt_navigator/agents/research_agent.py`)** — Hybrid BM25 + TF-IDF search over 18 verified official Egyptian sources (`data/knowledge_base/corpus.json`), source URL & retrieval-date citations, cross-session memory recall, uncertainty tagging, and superseded law detection (Law 141/2004 vs. Law 152/2020).
3. **Document Verification Agent (`src/egypt_navigator/agents/verification_agent.py`)** — PDF extraction & Tesseract `eng+ara` OCR, 17-field structured extraction (National ID, Real Estate Publicity Proof of Date / `إثبات تاريخ`, PoA clauses, expiry dates), cross-document fuzzy name/address consistency checks, and `authenticity_verified=False`.
4. **Planning Agent (`src/egypt_navigator/agents/planning_agent.py`)** — NetworkX DAG procedural dependency resolution, cross-session step restoration, active Reflexion lesson injection, and **dynamic replanning** when documents are missing, expired, quarantined, or rejected by the simulated portal.
5. **Compliance & Security Agent (`src/egypt_navigator/agents/compliance_agent.py`)** — Hardened prompt-injection scanner (NFKC normalization, zero-width stripping, de-spacing, Base64 decoding, EN/AR patterns, roleplay/exfiltration/spoofing detection), PostgreSQL `QUARANTINED` persistence, Law 6/2025 exclusions, and mandatory human escalation.
6. **Conversational Layer (`src/egypt_navigator/agents/conversation.py`)** — Multi-turn conversational router (`POST /chat`) supporting `advice_only` vs. `plan_with_approval` autonomy modes, smart project/industry case naming, clarifying questions, targeted Q&A, and natural-language step completion.

### Ten Pydantic-Validated Tools (`src/egypt_navigator/tools/`)
Every tool enforces Pydantic v2 input validation, per-call timeouts, exponential retry on transient errors, structured `ToolError` payloads, OTel tracing spans, and Prometheus metrics:
`official_document_search` · `pdf_document_extractor` · `ocr_document_reader` · `document_requirement_checker` · `application_checklist_generator` · `procedural_dependency_planner` · `user_case_database` · `simulated_government_portal` · `application_status_checker` · `notification_simulator`

### Model Context Protocol (MCP) Server (`src/egypt_navigator/mcp_server.py`)
Runs over both **`stdio`** (for IDE/desktop MCP clients) and **`streamable-http`** (`http://localhost:8001/mcp` in Docker Compose):
- **10 MCP Tools:** All 10 typed tools wired to `ToolRegistry`.
- **18+ MCP Resources:** `egypt://knowledge-base/catalog` and `egypt://knowledge-base/doc/{doc_id}`.
- **2 Grounded MCP Prompts:** `egypt_business_roadmap` and `verify_egyptian_document`.
- **Operations & Auth:** Exposes `/health` and `/metrics` (scraped by Prometheus) plus optional `API_AUTH_TOKEN` (`X-API-Key` / `Bearer`) enforcement.

---

## Security, Privacy & Compliance Controls

- **Per-Agent Least-Privilege Tool RBAC (`src/egypt_navigator/tools/registry.py`):** `ScopedToolRegistry` restricts every agent to its exact `AGENT_TOOL_ALLOWLIST` (e.g., `ResearchAgent` cannot call `simulated_government_portal`; `DocumentVerificationAgent` cannot write cases). Unauthorized calls fail with `TOOL_RBAC_DENIED`.
- **Filesystem Sandboxing (`src/egypt_navigator/tools/sandbox.py`):** `pdf_document_extractor` and `ocr_document_reader` validate canonical paths against allowed workspace directories (`data/uploads`, `data/synthetic_docs`, `data/knowledge_base`) and block path traversal (`../`, `/etc/passwd`, `C:\Windows\...`) with `SANDBOX_VIOLATION`.
- **Container Hardening (`docker-compose.yml`):** `fastapi`, `streamlit`, and `mcp-server` run with `security_opt: [no-new-privileges:true]` and `cap_drop: [ALL]`.
- **Prompt-Injection Defense & Red-Teaming:** Hardened scanner reduced Red-Team Attack Success Rate across 40 adversarial payloads from **`90.0%` (36/40) to `5.0%` (2/40)**; poisoned files are marked `QUARANTINED` in PostgreSQL and force human review.
- **PII Redaction & Zero Secrets in Git:** Automatic redaction of 14-digit Egyptian National IDs, emails, phone numbers, and tokens across DB JSON, Tempo spans, and Loki logs; automated secret scanning (`scripts/check_git_secrets.py`) verified **0 real secrets** across the working tree and Git history.
- **7-Layer MAESTRO Threat Model:** Documented in [`docs/MAESTRO_THREAT_MODEL.md`](docs/MAESTRO_THREAT_MODEL.md).

---

## Observability, Drift Detection & Alerting

- **OpenTelemetry Tracing → Grafana Tempo (`:3200`):** End-to-end spans across FastAPI, all 5 agents, all 10 tools, and LLM calls.
- **Prometheus Metrics (`:9090`):** Scrapes `fastapi:8000/metrics`, `streamlit:8502/metrics`, and `mcp-server:8001/metrics` — tracking agent/tool throughput, latencies, error rates, token usage, model versions, estimated cost, security events, and drift scores.
- **Structured Logs → Grafana Loki (`:3100`):** PII-redacted JSON logs correlated by `trace_id` and `span_id`.
- **Statistical Drift Detection (`src/egypt_navigator/observability/drift.py`):** Live Population Stability Index (PSI) and two-sample Kolmogorov–Smirnov (KS) detector exposed at `GET /observability/drift`.
- **4 Verified Firing Alert Rules (`monitoring/prometheus/alerts/navigator_alerts.yml`):** `PromptInjectionDetected`, `HighToolErrorRate`, `DataOrLatencyDriftDetected`, and `PortalRejectionSpike` — verified firing end-to-end during the 350-session Traffic Simulator run.

---

## Verified Evaluation, Ablation & Benchmark Results

All evaluation datasets (`data/eval/`) use cross-platform portable relative paths and are enforced automatically on push/PR via GitHub Actions CI ([`.github/workflows/ci-eval.yml`](.github/workflows/ci-eval.yml) + [`scripts/run_ci_gates.py`](scripts/run_ci_gates.py)):

| Evaluation / Verification Suite | Reproducible Command | Verified Result |
|---|---|---|
| **Automated Pytest Suite (13 Modules)** | `pytest -q` | **43/43 passed** (incl. MCP server, C3 autonomy UX, case naming, C12 RBAC/sandbox & **150+ fuzz cases**) |
| **Single-Agent vs. Five-Agent Ablation (C8)** | `python scripts/evaluate_multi_vs_single_ablation.py` | **5-Agent `59/60 (98.33%)`** vs. **Single-Agent `44/60 (73.33%)`**; Edge/Adv **`94.44%` vs. `11.11%`**; Security Quarantine & Replanning **`100%` vs. `0%`**; Mean/P95 Latency `111.22/136.42 ms` vs. `3.85/4.65 ms` |
| **60×5 E2E Agent Evaluation (300 Runs)** | `python scripts/evaluate_e2e_suite.py` | **300/300 passed** (`30%` edge/adv), Tool Recall / Precision / F1 / Param Acc = `1.0000`, Hallucination-Free = `1.0000` |
| **Official KB Retrieval (36 Queries)** | `python scripts/evaluate_retrieval.py` | `Recall@1 = 0.9028`, `Recall@3/5/10 = 1.0000`, `MRR = 0.9815` |
| **Judge Calibration (30 Human Labels)** | `python scripts/evaluate_judge_calibration.py` | Exact Agreement = `1.0000`, Cohen's Kappa = `1.0000`, Pearson `r = 0.9675`, Spearman `rho = 0.9160` |
| **2-Model Live Comparison (36 Queries)** | `python scripts/evaluate_model_comparison.py` | `hybrid-bm25-tfidf` (`17.89 ms`, `R@3 = 1.0`, `$0.00`) vs. `aubmindlab/bert-base-arabertv02` (`101.39 ms`, Pure Dense `R@3 = 0.6806`, Neural-Hybrid `R@3 = 1.0`, `$1.13e-06`) + Cloud LLM hook |
| **Reflexion Learning (16 Held-Out Cases)** | `python scripts/evaluate_learning.py` | Held-out Macro F1 **`0.7007 → 1.0000 (+0.2993)`**, Recall `0.5501 → 1.0000`, Exact Match `0/16 → 16/16` |
| **50/50 A/B Test & Shadow Eval** | `POST /experiments/ab-shadow` | A/B `z = 4.0`, `p = 6.3e-05`; Shadow Eval `16/16` wins → `PROMOTE_V2` |
| **Red-Team Security Suite (40 Attacks)** | `python scripts/run_redteam_eval.py` | Attack Success Rate reduced **`0.9000` (36/40) → `0.0500` (2/40)** (`-0.8500` reduction) |
| **Clean-Env Monitoring Verification** | `python scripts/verify_phase4.py` | **8/8 checks PASSED**: 350 sessions, 316 persisted runs, **4/4 alerts firing**, Tempo/Loki PII-free, Grafana live |
| **Secret & Git-History Scanner (C12)** | `python scripts/check_git_secrets.py` | **0 real secrets found** across working tree & Git history |

---

## Local Development & Testing

```powershell
# 1. Install dependencies
pip install -e ".[dev]"

# 2. Run the full test suite (requires PostgreSQL 16 on localhost:5432 or TEST_DATABASE_URL)
pytest -q

# 3. Run the CI regression gates locally (secret scan + pytest + 8 numeric gates)
python scripts/run_ci_gates.py

# 4. Run the MCP server locally over stdio (for IDE / desktop MCP clients)
python -m egypt_navigator.mcp_server --transport stdio
```

---

## Repository Structure & Documentation Artifacts

```text
egypt-paperwork-navigator/
├── .github/workflows/ci-eval.yml      # GitHub Actions CI: Postgres 16 + Tesseract + secret scan + pytest + 8 gates
├── docker-compose.yml                 # 8 core services + 9th traffic-simulator profile
├── Dockerfile                         # Python 3.11 + Tesseract OCR (eng + ara)
├── data/
│   ├── knowledge_base/                # 18 official Egyptian regulatory sources (corpus.json + PDFs)
│   ├── synthetic_docs/                # 13 clearly watermarked [SYNTHETIC] test docs (PDF, PNG, TXT)
│   └── eval/                          # 5 structured evaluation datasets + reproducible JSON reports
├── monitoring/                        # Prometheus config/alerts, Grafana provisioning/dashboards, Tempo, Loki
├── scripts/                           # Traffic simulator, eval suites, ablation, CI gates, secret scanner, PDF/PPTX exporters
├── src/egypt_navigator/
│   ├── agents/                        # 5 specialized agents + ConversationalNavigator + protocol/guards
│   ├── api/                           # FastAPI REST backend (21 routes)
│   ├── db/                            # SQLAlchemy 2.0 PostgreSQL schema (13 tables)
│   ├── knowledge/                     # Official catalog + Hybrid BM25/TF-IDF retriever
│   ├── learning/                      # Reflexion engine + A/B & Shadow experiment runner
│   ├── memory/                        # Per-user isolated PostgreSQL MemoryManager (write/TTL policies)
│   ├── observability/                 # OTel tracing, Prometheus metrics, Loki logs, PII redaction, PSI/KS drift
│   ├── tools/                         # 10 Pydantic-validated tools + ScopedToolRegistry RBAC + sandbox
│   ├── ui/streamlit_app.py            # 6-tab interactive Streamlit GUI
│   └── mcp_server.py                  # Streamable-HTTP & stdio MCP Server
├── tests/                             # 13 automated pytest modules (43 tests + 150+ fuzz cases)
└── docs/                              # Final reports, threat model, RCAs, presentation & study guide
```

### Key Documentation Artifacts
- **APA 7th Edition Capstone Report (PDF):** [`docs/EUI_Capstone_Report_APA7.pdf`](docs/EUI_Capstone_Report_APA7.pdf)
- **Oral Defense Study Guide, Single-vs-Multi Comparison & 20-Q Quiz (PDF):** [`docs/Oral_Defense_13_Criteria_Quiz_Updated.pdf`](docs/Oral_Defense_13_Criteria_Quiz_Updated.pdf)
- **Defense Presentation Deck (14 Slides):** [`docs/Egyptian_Paperwork_Navigator_Presentation.pptx`](docs/Egyptian_Paperwork_Navigator_Presentation.pptx) & [`docs/Egyptian_Paperwork_Navigator_Presentation.pdf`](docs/Egyptian_Paperwork_Navigator_Presentation.pdf)
- **Technical Handbook:** [`docs/Egyptian_Paperwork_Navigator_Documentation.pdf`](docs/Egyptian_Paperwork_Navigator_Documentation.pdf) & [`docs/PROJECT_DOCUMENTATION.md`](docs/PROJECT_DOCUMENTATION.md)
- **7-Layer MAESTRO Threat Model:** [`docs/MAESTRO_THREAT_MODEL.md`](docs/MAESTRO_THREAT_MODEL.md)
- **3 Production/Evaluation Root-Cause Analyses:** [`docs/ROOT_CAUSE_ANALYSES.md`](docs/ROOT_CAUSE_ANALYSES.md)
- **Clean-Environment Monitoring & Simulator Report:** [`docs/PHASE4_VERIFICATION_REPORT.md`](docs/PHASE4_VERIFICATION_REPORT.md)
- **UX User-Testing Protocol & Observed Results (C3):** [`docs/C3_USER_TEST_PROTOCOL.md`](docs/C3_USER_TEST_PROTOCOL.md) & [`docs/C3_USER_TEST_RESULTS.md`](docs/C3_USER_TEST_RESULTS.md)
