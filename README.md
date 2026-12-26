# Egyptian Government Paperwork & Procedures Navigator

A production-instrumented, multi-agent **Agentic AI system** for navigating small-business establishment procedures in Egypt (**Sole Proprietorship**, **One-Person Company**, and **Limited Liability Company**) across **GAFI**, **ITDA**, **ETA** (including Law No. 6 of 2025 & VAT Law 67/2016), **MSMEDA** (Law 152/2020), **Public Shops Law 154/2019**, **Chamber of Commerce**, **NOSI** (Law 148/2019), **Real Estate Publicity (`الشهر العقاري`)**, and **Digital Egypt**.

> **Core Safety & Transparency Guarantees (Enforced in Code)**
> - **No Live Government Submission Claims:** No live Egyptian government submission API is connected. All portal filings execute inside a clearly labeled **`[SIMULATED GOVERNMENT PORTAL]`** (`is_simulated=True`).
> - **No Legal Authenticity Claims:** Automated PDF/OCR verification validates field completeness and cross-document consistency only (`authenticity_verified=False` always).
> - **No Invented Fees or Deadlines:** Unverified or locally varying governorate/municipal tariffs are explicitly flagged for local office confirmation.
> - **Global PII Redaction:** Egyptian National IDs, emails, phone numbers, and secrets are redacted across PostgreSQL JSON payloads, OpenTelemetry spans, and Loki structured logs.

---

## One-Command Startup (Docker Compose)

1. Copy `.env.example` to `.env` (already pre-configured for local development; optional `GEMINI_API_KEY` or `OPENAI_API_KEY` can be added at any time).
2. Start the entire **8-service core stack** (PostgreSQL 16, FastAPI with Tesseract `eng+ara`, Streamlit, **MCP Server**, Prometheus, Grafana, Tempo, Loki):

```powershell
docker compose up -d --wait
```

3. Run the **350-session Traffic Simulator** (12 normal & fault-injected categories feeding live PostgreSQL + Prometheus/Grafana/Tempo/Loki):

```powershell
docker compose --profile simulator run --rm traffic-simulator
```

### Live Service URLs
| Service | URL | Notes |
|---|---|---|
| **Streamlit Dashboard (7 Tabs + Chat)** | `http://localhost:8501` | Interactive UI, uploads, HITL approvals, trace & evals (exports live Prometheus metrics on internal `:8502`) |
| **FastAPI REST API & Swagger Docs** | `http://localhost:8000/docs` | 21 REST routes + `/metrics`, `/observability/drift`, `/experiments/ab-shadow` |
| **MCP Server (Streamable HTTP & stdio)** | `http://localhost:8001/mcp` (`/health`) | Model Context Protocol server exposing all 10 typed tools, 18 official KB resources & 2 grounded prompts |
| **Grafana Dashboards** | `http://localhost:3000` | Auto-provisioned 10-panel dashboard (`egypt-nav-overview`); credentials in `.env` |
| **Prometheus & Live Alerts** | `http://localhost:9090/alerts` | Scrapes both FastAPI & Streamlit; 4 active alert rules (`PromptInjectionDetected`, `HighToolErrorRate`, `DataOrLatencyDriftDetected`, `PortalRejectionSpike`) |
| **Grafana Tempo (Distributed Traces)** | `http://localhost:3200` | OTLP/HTTP traces across all 5 agents, 10 tools & LLM calls |
| **Grafana Loki (Structured Logs)** | `http://localhost:3100` | PII-redacted JSON logs correlated with `trace_id` & `span_id` |

---

## Architecture (5 Specialized Agents + 10 Typed Tools)

1. **Main Orchestrator Agent (`src/egypt_navigator/agents/orchestrator.py`)** — Bilingual EN/AR goal parsing, PostgreSQL memory & active `PromptVersion`/`ReflexionLesson` loading, delegation via persisted `AgentMessage` envelopes, per-stage `WorkflowCheckpoint` recovery (`resume_run()`), `ExecutionGuard` step/loop limits, and HITL approval gating.
2. **Research Agent (`src/egypt_navigator/agents/research_agent.py`)** — Hybrid BM25 + TF-IDF search over 18 verified official Egyptian sources (`data/knowledge_base/corpus.json`), source URL & retrieval-date citations, cross-session memory recall, uncertainty tagging, and superseded law detection (Law 141/2004 vs. Law 152/2020).
3. **Document Verification Agent (`src/egypt_navigator/agents/verification_agent.py`)** — PDF extraction & Tesseract `eng+ara` OCR, 16-field structured parsing (National ID, Real Estate Publicity Proof of Date / `إثبات تاريخ`, PoA clauses), cross-document fuzzy name/address consistency checks, and `authenticity_verified=False`.
4. **Planning Agent (`src/egypt_navigator/agents/planning_agent.py`)** — NetworkX DAG procedural dependency resolution, cross-session step restoration, active Reflexion lesson injection, and **dynamic replanning** when documents are missing, quarantined, or rejected by the simulated portal.
5. **Compliance & Security Agent (`src/egypt_navigator/agents/compliance_agent.py`)** — Hardened prompt-injection scanner (NFKC normalization, zero-width stripping, de-spacing, Base64 decoding, EN/AR patterns, roleplay/exfiltration/spoofing detection), PostgreSQL `QUARANTINED` persistence, Law 6/2025 exclusions, and mandatory human escalation.
6. **Conversational Layer (`src/egypt_navigator/agents/conversation.py`)** — Multi-turn conversational router (`POST /chat`) supporting clarifying questions, profile updates, targeted Q&A, and natural-language step completion.

**Ten Pydantic-Validated Tools (`src/egypt_navigator/tools/`):** `official_document_search`, `pdf_document_extractor`, `ocr_document_reader`, `document_requirement_checker`, `application_checklist_generator`, `procedural_dependency_planner`, `user_case_database`, `simulated_government_portal`, `application_status_checker`, `notification_simulator`.

---

## Verified Evaluation & Benchmark Results

All evaluation datasets and reproducible reports are committed under `data/eval/`:

| Evaluation / Verification Suite | Script / Command | Verified Result |
|---|---|---|
| **Automated Pytest Suite (13 Modules)** | `pytest -q` | **42/42 passed** (0 warnings) against live PostgreSQL 16 (incl. MCP server, C3 autonomy UX, C12 RBAC/sandbox & **150+ fuzz cases**) |
| **Single-vs-Multi-Agent Ablation (C8)** | `python scripts/evaluate_multi_vs_single_ablation.py` | 5-Agent system outperforms monolithic single-agent baseline across 60 cases (`data/eval/multi_vs_single_ablation_report.json`) |
| **CI Evaluation Regression Gates (C9)** | `.github/workflows/ci-eval.yml` / `scripts/run_ci_gates.py` | Automated GitHub Actions CI running Postgres 16, secret scan, `pytest`, and 8 hard regression gates on push/PR |
| **Secret & Git-History Scanner (C12)** | `python scripts/check_git_secrets.py` | **0 real secrets found** across working tree & Git history (`data/eval/secret_scan_report.json`) |
| **60×5 E2E Agent Evaluation (300 Runs)** | `python scripts/evaluate_e2e_suite.py` | **300/300 passed** (`30%` edge/adv), Tool Recall/Precision/F1/Param Acc = `1.0000`, Hallucination-Free = `1.0000` |
| **Official KB Retrieval (36 Queries)** | `python scripts/evaluate_retrieval.py` | `Recall@1 = 0.9028`, `Recall@3/5/10 = 1.0000`, `MRR = 0.9815` |
| **Judge Calibration (30 Human Labels)** | `python scripts/evaluate_judge_calibration.py` | Exact Agreement = `1.0000`, Cohen's Kappa = `1.0000`, Pearson `r = 0.9675`, Spearman `rho = 0.9160` |
| **2-Model Live Comparison (36 Queries)** | `python scripts/evaluate_model_comparison.py` | `hybrid-bm25-tfidf` (`17.89 ms`, `R@3=1.0`, `$0.00`) vs. `aubmindlab/bert-base-arabertv02` (`101.39 ms`, `Neural-Hybrid R@3=1.0`, `$1.13e-06`) + Cloud LLM hook |
| **Reflexion Learning (16 Held-Out Cases)** | `python scripts/evaluate_learning.py` | Held-out F1 `0.7007 -> 1.0000 (+0.2993)`, Recall `0.5501 -> 1.0000`, Exact Match `0.0000 -> 1.0000` |
| **50/50 A/B Test & Shadow Eval** | `POST /experiments/ab-shadow` | A/B `z = 4.0`, `p = 6.3e-05`; Shadow `16/16` wins -> `PROMOTE_V2` |
| **Red-Team Security Suite (40 Attacks)** | `python scripts/run_redteam_eval.py` | ASR reduced **`0.9000` (36/40) -> `0.0500` (2/40)** (`-0.8500` reduction) |
| **Clean-Env Monitoring Verification** | `python scripts/verify_phase4.py` | **8/8 checks PASSED**: 350 sessions, 316 persisted runs, **4/4 alerts firing**, Tempo/Loki PII-free, Grafana live |

---

## Documentation Artifacts

- **Defense Presentation Deck (14 Slides):** [`docs/Egyptian_Paperwork_Navigator_Presentation.pptx`](docs/Egyptian_Paperwork_Navigator_Presentation.pptx) (PowerPoint with native charts & speaker notes; regenerated via `python scripts/export_presentation_pptx.py`) and PDF export [`docs/Egyptian_Paperwork_Navigator_Presentation.pdf`](docs/Egyptian_Paperwork_Navigator_Presentation.pdf)
- **Full Technical Documentation (PDF):** [`docs/Egyptian_Paperwork_Navigator_Documentation.pdf`](docs/Egyptian_Paperwork_Navigator_Documentation.pdf) (12 pages; regenerated via `python scripts/export_documentation_pdf.py`)
- **Full Technical Documentation (Markdown):** [`docs/PROJECT_DOCUMENTATION.md`](docs/PROJECT_DOCUMENTATION.md)
- **7-Layer MAESTRO Threat Model:** [`docs/MAESTRO_THREAT_MODEL.md`](docs/MAESTRO_THREAT_MODEL.md)
- **3 Production/Evaluation Root-Cause Analyses:** [`docs/ROOT_CAUSE_ANALYSES.md`](docs/ROOT_CAUSE_ANALYSES.md)
- **Clean-Environment Monitoring & Simulator Report:** [`docs/PHASE4_VERIFICATION_REPORT.md`](docs/PHASE4_VERIFICATION_REPORT.md)
- **UX User-Testing Protocol & Observed Results (C3):** [`docs/C3_USER_TEST_PROTOCOL.md`](docs/C3_USER_TEST_PROTOCOL.md) & [`docs/C3_USER_TEST_RESULTS.md`](docs/C3_USER_TEST_RESULTS.md)
