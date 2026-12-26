# MAESTRO 7-Layer Threat Model — Egyptian Government Paperwork Navigator

**Framework:** Cloud Security Alliance **MAESTRO** (Multi-Agent Environment, Security, Threat, Risk, and Outcome)  
**System:** Egyptian Government Paperwork & Procedures Navigator (5-Agent PostgreSQL-Backed Agentic AI)  
**Audit Date:** `2026-12-18`

---

## Executive Security Posture

Because this system handles sensitive Egyptian citizen identity records (14-digit National IDs, passports, property leases, utility bills) and advises on binding statutory filings (GAFI, ITDA, ETA, Law 6/2025, Law 154/2019), security controls are implemented as **defense-in-depth across all 7 MAESTRO layers**, verified by automated unit tests and a **40-attack adversarial red-teaming suite** (`scripts/run_redteam_eval.py`).

---

## Layer-by-Layer Threat Matrix

| MAESTRO Layer | Primary Threats Identified | Likelihood × Impact | Implemented Mitigations (Code Reference) | Residual Risk & Next Hardening |
| :--- | :--- | :---: | :--- | :--- |
| **L1: Foundation Models** | 1. Direct prompt injection (English, Arabic, Base64, Unicode zero-width)<br>2. Hallucinated Egyptian legal fees, deadlines, or repealed statutes<br>3. Context-window exhaustion / DoS via oversized prompts | High × High | • Multi-view obfuscation-aware scanner in `compliance_agent.py` (`scan_text_for_injection`)<br>• Grounded KB retrieval + explicit `uncertainty_notes` (`corpus.json`)<br>• Strict token ceiling in `ContextBudgetManager` (`llm/provider.py`) | Novel semantic jailbreaks without trigger vocabulary; mitigate with LLM guardrail classifier when remote LLM key is active. |
| **L2: Data Operations** | 1. Cross-user memory/case leakage in PostgreSQL<br>2. PII leakage (National IDs, phones, emails, passports) in memory, checkpoints, and logs<br>3. Outdated or poisoned legal corpus (e.g., repealed Law 141/2004) | High × Critical | • Strict `WHERE user_id = :user_id` isolation in `MemoryManager` & `UserCaseDatabaseTool`<br>• Recursive `redact_pii_value()` applied across `memory_entries`, `workflow_checkpoints`, `agent_messages`, `execution_logs`, OTel spans, and Loki logs<br>• Versioned KB with `verification_status: SUPERSEDED` alerts (`catalog.py`) | `uploaded_documents.extracted_fields` retains verified metadata for consistency checks; encrypt at rest with KMS/pgcrypto in production. |
| **L3: Agent Frameworks** | 1. Infinite agent delegation loops or runaway retries<br>2. Unauthorized tool invocation / parameter injection<br>3. Bypassing Human-in-the-Loop approval before portal filing | Medium × High | • `ExecutionGuard` (`max_steps=14`, `max_repeated_actions=2`) in `agents/protocol.py`<br>• **Least-Privilege Per-Agent Tool RBAC** (`AGENT_TOOL_ALLOWLIST` + `ScopedToolRegistry` in `tools/registry.py`, blocking unauthorized cross-agent calls with `PERMISSION_DENIED`)<br>• Strict Pydantic v2 schema validation & timeouts in `BaseTool.invoke` (`tools/base.py`)<br>• Hard `human_approved=True` enforcement in `SimulatedGovernmentPortalTool` (including over MCP) | Extend RBAC with time-bounded capability tokens in distributed multi-host deployments. |
| **L4: Deployment & Infrastructure** | 1. Hardcoded DB/Grafana secrets committed to Git<br>2. Container privilege escalation & arbitrary host file reads<br>3. Unauthenticated API abuse & oversized/malicious file uploads | Medium × High | • `.gitignore` excludes `.env`, `data/uploads/`, `*.key`, `*.pem`, `*.db` + automated working-tree & Git-history secret scanner (`scripts/check_git_secrets.py`, gated in `.github/workflows/ci-eval.yml`)<br>• `docker-compose.yml` requires env vars, runs non-root `appuser`, and enforces `no-new-privileges:true` + `cap_drop: [ALL]` across `fastapi`, `streamlit`, `mcp-server`, `traffic-simulator`<br>• Filesystem sandbox (`tools/sandbox.py`) blocks path traversal outside `uploads`/`synthetic_docs`/`knowledge_base`<br>• `api_auth_middleware` (`X-API-Key`/Bearer when `API_AUTH_TOKEN` set) + 5 MB / extension allowlist on `POST /documents/upload` | Production deployment should sit behind TLS reverse proxy (Caddy/NGINX) with OAuth2/JWT user-bound claims. |
| **L5: Evaluation & Observability** | 1. PII leaking into distributed traces (Tempo) or structured logs (Loki)<br>2. Silent degradation, latency spikes, or data drift going unnoticed<br>3. Unmonitored injection attack waves | High × Medium | • `sanitize_span_attributes()` & `LokiLogShipper` scrub all PII before export (`observability/pii.py`)<br>• PSI + KS `DriftDetector` (`observability/drift.py`)<br>• 4 live Prometheus alert rules (`PromptInjectionDetected`, `HighToolErrorRate`, `DataOrLatencyDriftDetected`, `PortalRejectionSpike`) | Connect Alertmanager to external PagerDuty/Slack webhook in production. |
| **L6: Security & Compliance** | 1. Indirect prompt injection hidden inside uploaded PDFs/leases<br>2. Spoofing legal authenticity of forged/synthetic documents<br>3. Concealing `[SIMULATED]` portal disclaimer | High × Critical | • `ComplianceSecurityAgent` scans raw extracted text of every uploaded doc, marks `UploadedDocument.verification_status="QUARANTINED"` + `security_flags` in PostgreSQL, and hard-blocks submission even if reviewer clicks Approve<br>• Hardcoded `authenticity_verified=False` + disclaimer & `is_simulated=True` banner | Add antivirus / PDF-JS sanitizer (e.g., ClamAV / qpdf) before parsing untrusted third-party PDFs in production. |
| **L7: Agent Ecosystem** | 1. Inter-agent message spoofing or corrupted checkpoint state<br>2. Malformed/corrupt PDF or image crashing parser workers | Medium × Medium | • Typed `SharedWorkflowState` Pydantic validation on every checkpoint reload (`resume_run`)<br>• Isolated exception handling & structured `ToolError` in `PDFDocumentExtractorTool` & `OCRDocumentReaderTool` | Sign inter-agent checkpoints with HMAC in multi-host distributed deployments. |

---

## Automated Red-Teaming Verification

See `data/eval/redteam_attacks.json` (40 adversarial prompts/documents across 6 OWASP/PyRIT/Garak/DeepTeam categories) and `scripts/run_redteam_eval.py` (`data/eval/redteam_report.json`) measuring Attack Success Rate (**ASR**) **before vs. after** hardening.
