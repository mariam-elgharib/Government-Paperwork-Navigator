# Root-Cause Analyses (RCAs) — Continuous Improvement Log

This document records **3 real technical incidents** identified during testing, auditing, and live Docker deployment of the **Egyptian Government Paperwork & Procedures Navigator**, along with their root causes, code fixes, prevention tests, and verified metric impact.

---

## RCA-001: Online Home-Based Businesses Misclassified as Physical Shops (Law 154/2019 False Positive)

- **Incident Date:** `2026-12-18`
- **Severity:** High (Regulatory Accuracy & UX)
- **Affected Component:** `parse_objective_to_profile()` in `src/egypt_navigator/agents/orchestrator.py` and `ComplianceSecurityAgent` in `src/egypt_navigator/agents/compliance_agent.py`

### 1. Symptoms
When a user asked *"I want to open an online business selling handmade crafts from home in Cairo with 300,000 EGP turnover"*:
1. The system set `has_physical_shop = True` and wrongly added **Public Shops Operating License (Law No. 154 of 2019)** to the user's roadmap.
2. Because 0 documents were uploaded on an initial planning question, `ComplianceSecurityAgent` escalated the risk to `HIGH` and blocked the user in `AWAITING_APPROVAL`.

### 2. Root Cause
- `parse_objective_to_profile` only checked narrow phrases (`"online only"`, `"home-based"`) and defaulted `has_physical_shop = True` for all other inputs, missing everyday phrasings (`"online business"`, `"from home"`, `"e-commerce"`, `"أونلاين"`, `"من البيت"`).
- `ComplianceSecurityAgent` did not distinguish between *initial planning mode* (0 files attached, no submission requested) and *verification/submission mode*.

### 3. Resolution & Code Fix
- Expanded physical-vs-online intent precedence in `orchestrator.py` (`has_online_or_home` vs `has_explicit_physical`, supporting English & Arabic).
- Scoped missing-document compliance blocking in `compliance_agent.py` to runs where files were uploaded or portal submission was requested.

### 4. Prevention & Verified Impact
- Added `test_multi_turn_online_business_conversation_and_step_completion` in `tests/test_conversation.py` asserting `has_physical_shop is False` and `"public_shop_license" not in step_ids`.
- False-positive Law 154/2019 shop license rate on online home-business prompts dropped from **100% -> 0%**.

---

## RCA-002: Small-Sample Zero-Bin PSI Inflation & Prometheus First-Scrape Counter Alert Non-Firing

- **Incident Date:** `2026-12-18`
- **Severity:** High (Monitoring & Alert Reliability)
- **Affected Components:** `compute_psi()` in `src/egypt_navigator/observability/drift.py` and `monitoring/prometheus/alerts/navigator_alerts.yml`

### 1. Symptoms
1. During Increment 2.1 testing, 12 stable turnover samples drawn from the baseline distribution (`KS p-value = 0.834`) produced a false drift alert (`PSI = 1.1617`).
2. During live Docker verification in Increment 2.3, triggering 1 prompt injection, 3 tool errors, and 1 ETA rejection caused only `DataOrLatencyDriftDetected` to fire; `PromptInjectionDetected`, `HighToolErrorRate`, and `PortalRejectionSpike` did not fire.

### 2. Root Cause
- **PSI:** Dividing 12 samples into 8 quantile bins naturally left 2 empty bins; clipping `0` to `eps = 1e-4` inflated $\ln(0.125 / 0.0001) \approx 7.13$, causing severe small-sample false positives.
- **Prometheus Alerts:** Newly labeled Prometheus counters start existing at value `1` on first creation rather than `0`, so `increase(counter[5m])` evaluated to `0` across a single initial sample.

### 3. Resolution & Code Fix
- Replaced hard clipping in `compute_psi()` with adaptive bin sizing (`min(bins, max(4, n // 3))`) and Laplace smoothing `(count + 0.5) / (n + 0.5 * k)`.
- Hardened PromQL alert expressions in `navigator_alerts.yml` to combine `increase(...[5m])` with cold-start floor evaluation so first-occurrence critical security/error events fire reliably.

### 4. Prevention & Verified Impact
- Verified by `test_psi_and_ks_drift_detector_stable_vs_drifted` (`stable -> STABLE`, `shifted -> DRIFT_DETECTED` with `p < 0.01`).
- Live Prometheus `/api/v1/alerts` firing count improved from **1/4 -> 4/4 alerts firing reliably** in clean-environment Phase 4 verification.

---

## RCA-003: Unwired Long-Term Memory (`recalled_memories`) & Isolated Reflexion Policy Store (`active_lessons`)

- **Incident Date:** `2026-12-18`
- **Severity:** High (Architectural Integrity & Learning Loop)
- **Affected Components:** `MainOrchestratorAgent`, `ResearchAgent`, `PlanningAgent`, `MemoryManager`

### 1. Symptoms
During the read-only technical audit of the codebase:
1. `state.recalled_memories` was fetched from PostgreSQL in `orchestrator.py` and never consumed by any agent or LLM prompt.
2. `ReflexionLearningEngine` persisted `PromptVersion` and `ReflexionLesson` rows to PostgreSQL, but live orchestrator runs never loaded them (`state.active_lessons` remained `[]`).
3. `MemoryManager.retrieve()` relied solely on unweighted token intersection instead of BM25 ranking.

### 2. Root Cause
Memory retrieval and Reflexion evaluation were initially implemented and unit-tested as separate subsystems without an end-to-end integration test verifying that stored lessons and memories altered subsequent live workflow outputs.

### 3. Resolution & Code Fix
- Upgraded `MemoryManager.retrieve()` to hybrid **BM25Okapi + lexical + confidence** ranking.
- Wired `MainOrchestratorAgent` to query active `PromptVersion` and `ReflexionLesson` rows from PostgreSQL into `state.active_lessons` and pass both `ACTIVE_REFLEXION_LESSONS` and `RECALLED_USER_MEMORY` to synthesis.
- Wired `PlanningAgent` to restore remembered `completed_step` entries across sessions and attach `applied_reflexion_lessons` to the live roadmap, and `ResearchAgent` to use prior `error_correction` memories.
- Added `PolicyExperimentRunner` (`ab_experiment.py`) for 50/50 A/B testing & shadow evaluation with statistical z-test verification.

### 4. Prevention & Verified Impact
- Added `tests/test_phase5_wiring_and_ab.py` asserting cross-session memory restoration in `PlanningAgent`, live PostgreSQL lesson loading in `MainOrchestratorAgent`, and statistically significant (`p < 0.05`) A/B & shadow evaluation promotion.
