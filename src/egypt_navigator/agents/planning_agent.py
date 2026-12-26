"""D. Planning Agent: Personalized procedural roadmap, DAG dependencies, and dynamic replanning."""

from __future__ import annotations

import time
from typing import Any

from egypt_navigator.agents.protocol import AgentMessage, SharedWorkflowState
from egypt_navigator.memory.manager import MemoryManager
from egypt_navigator.observability import (
    AGENT_DURATION,
    AGENT_EXECUTIONS_TOTAL,
    log_structured,
    traced_span,
)
from egypt_navigator.tools.registry import ToolRegistry


class PlanningAgent:
    """Generates dependency-ordered roadmaps and dynamically replans on gaps or rejections."""

    name = "PlanningAgent"

    def __init__(self, tools: ToolRegistry, memory: MemoryManager) -> None:
        self.tools = tools
        self.memory = memory

    def _derive_replan_events(self, state: SharedWorkflowState) -> list[dict[str, str]]:
        events: list[dict[str, str]] = list(state.replan_events)
        seen_reasons = {(e["target_step_id"], e["reason"]) for e in events}

        def add_event(event_type: str, target_step_id: str, reason: str, remediation: str) -> None:
            key = (target_step_id, reason)
            if key not in seen_reasons:
                seen_reasons.add(key)
                events.append(
                    {
                        "event_type": event_type,
                        "target_step_id": target_step_id,
                        "reason": reason,
                        "remediation_action": remediation,
                    }
                )

        target_primary = (
            "eta_tax_card"
            if state.profile.legal_form == "sole_proprietorship"
            else "gafi_incorporation_filing"
        )

        # Replan for missing fields / invalid stamps / expired docs
        for chk in state.verification_report.get("per_document_checks", []):
            missing_fields = chk.get("missing_fields", [])
            if "proof_of_date_stamp_from_real_estate_publicity" in missing_fields:
                add_event(
                    "missing_document",
                    target_primary,
                    f"Lease '{chk['filename']}' lacks Real Estate Publicity Proof of Date (إثبات تاريخ).",
                    "Visit local Real Estate Publicity office (الشهر العقاري) to stamp Proof of Date on lease agreement before ETA/ITDA filing.",
                )
            if "poa_self_contracting_clause" in missing_fields:
                add_event(
                    "missing_document",
                    "gafi_incorporation_filing",
                    f"Partner-agent PoA '{chk['filename']}' lacks 'contracting with oneself and others' clause.",
                    "Re-issue mechanized PoA explicitly including 'التعاقد مع النفس والغير' before GAFI LLC filing.",
                )
            for w in chk.get("warnings", []):
                if "EXPIRED" in w:
                    add_event(
                        "missing_document",
                        target_primary,
                        w,
                        f"Renew expired document '{chk['filename']}' and re-upload valid copy.",
                    )

        # Replan for cross-document inconsistencies
        for inc in state.verification_report.get("cross_document_inconsistencies", []):
            add_event(
                "missing_document",
                target_primary,
                inc,
                "Resolve name/address mismatch across National ID, Lease Agreement, and Utility Bill before submission.",
            )

        # Replan for quarantined prompt-injection documents
        for qdoc in state.compliance_report.get("quarantined_documents", []):
            add_event(
                "requirement_changed",
                target_primary,
                f"Document '{qdoc}' quarantined due to suspicious embedded instructions.",
                f"Replace '{qdoc}' with a clean official scan/copy and complete manual compliance review.",
            )

        # Replan for missing required documents when user has already started uploading docs
        if state.uploaded_file_paths:
            for missing_doc in state.verification_report.get("missing_documents", []):
                step_target = (
                    "itda_trade_name_clearance"
                    if missing_doc == "trade_name_certificate"
                    else (
                        "opc_bank_capital_deposit"
                        if missing_doc == "bank_deposit_certificate"
                        else target_primary
                    )
                )
                add_event(
                    "missing_document",
                    step_target,
                    f"Required document '{missing_doc}' has not been uploaded yet.",
                    f"Obtain and upload '{missing_doc}' before proceeding with {step_target}.",
                )

        # Replan for any rejected or missing-docs simulated applications
        for app in state.simulated_submissions:
            if app.get("status") in {"REJECTED", "MISSING_DOCUMENTS"}:
                authority = app.get("authority", "")
                step_map = {
                    "ETA": "eta_tax_card",
                    "GAFI": "gafi_incorporation_filing",
                    "ITDA": "itda_commercial_register",
                    "MSMEDA": "msmeda_classification",
                    "LOCAL_LICENSING_CENTER": "public_shop_license",
                    "NOSI": "nosi_social_insurance",
                }
                add_event(
                    "application_rejected",
                    step_map.get(authority, target_primary),
                    f"Simulated {authority} portal returned {app['status']}: {app.get('authority_feedback', '')}",
                    f"Correct deficiency reported by {authority} and resubmit after human approval.",
                )

        return events

    def run(self, state: SharedWorkflowState) -> AgentMessage:
        t0 = time.perf_counter()
        with traced_span(
            "agent.PlanningAgent",
            {
                "agent.name": self.name,
                "case.legal_form": state.profile.legal_form,
                "prompt.version": state.prompt_version,
            },
        ) as span:
            msg = self._run_impl(state)
            elapsed = max(0.0, time.perf_counter() - t0)
            AGENT_EXECUTIONS_TOTAL.labels(
                agent=self.name, status="ok", prompt_version=state.prompt_version
            ).inc()
            AGENT_DURATION.labels(agent=self.name).observe(elapsed)
            replan_applied = bool(state.roadmap.get("replan_applied", False))
            span.set_attribute("planning.total_steps", state.roadmap.get("total_steps", 0))
            span.set_attribute("planning.replan_applied", replan_applied)
            log_structured(
                component=self.name,
                event="DYNAMIC_REPLAN" if replan_applied else "AGENT_COMPLETED",
                run_id=state.run_id,
                total_steps=state.roadmap.get("total_steps", 0),
                replan_applied=replan_applied,
                duration_ms=round(elapsed * 1000, 2),
            )
            return msg

    def _run_impl(self, state: SharedWorkflowState) -> AgentMessage:
        profile = state.profile

        # Merge any previously completed steps remembered in PostgreSQL long-term memory
        completed_merged = list(state.completed_procedural_steps)
        memories_applied: list[str] = []
        for mem in state.recalled_memories:
            if mem.get("category") == "completed_step":
                step_id = (mem.get("structured_data") or {}).get("step_id")
                if step_id and step_id not in completed_merged:
                    completed_merged.append(step_id)
                    memories_applied.append(f"Restored completed step '{step_id}' from long-term memory.")
            elif mem.get("category") == "error_correction":
                memories_applied.append(f"Prior correction noted: {mem.get('content', '')[:140]}")
        state.completed_procedural_steps = completed_merged

        replan_events = self._derive_replan_events(state)
        state.replan_events = replan_events

        checklist_res = self.tools.call(
            "application_checklist_generator",
            {
                "legal_form": profile.legal_form,
                "activity_type": profile.activity_type,
                "has_physical_shop": profile.has_physical_shop,
                "estimated_annual_turnover_egp": profile.estimated_annual_turnover_egp,
                "has_foreign_founders": profile.has_foreign_founders,
                "uses_agent_poa": profile.uses_agent_poa,
                "agent_is_also_partner": profile.agent_is_also_partner,
                "has_employees": profile.has_employees,
                "is_importer_or_exporter": profile.is_importer_or_exporter,
                "governorate": profile.governorate,
            },
        )
        roadmap_res = self.tools.call(
            "procedural_dependency_planner",
            {
                "legal_form": profile.legal_form,
                "activity_type": profile.activity_type,
                "has_physical_shop": profile.has_physical_shop,
                "estimated_annual_turnover_egp": profile.estimated_annual_turnover_egp,
                "has_foreign_founders": profile.has_foreign_founders,
                "uses_agent_poa": profile.uses_agent_poa,
                "has_employees": profile.has_employees,
                "is_importer_or_exporter": profile.is_importer_or_exporter,
                "completed_steps": state.completed_procedural_steps,
                "replan_events": replan_events,
            },
        )

        state.checklist = checklist_res.data if checklist_res.ok else {}
        state.roadmap = roadmap_res.data if roadmap_res.ok else {}

        # Attach live Reflexion lessons loaded from PostgreSQL & recalled memories applied
        active_lesson_rules = [
            f"[{l.get('authority_scope', 'GENERAL')}] {l.get('corrective_rule', '')}"
            for l in state.active_lessons
            if l.get("corrective_rule")
        ]
        state.roadmap["applied_reflexion_lessons_count"] = len(active_lesson_rules)
        state.roadmap["applied_reflexion_lessons"] = active_lesson_rules[:10]
        state.roadmap["recalled_memories_applied"] = memories_applied[:6]
        state.roadmap["prompt_version"] = state.prompt_version

        # If Law 6/2025 exclusion applies, annotate roadmap step explicitly
        if profile.single_client_consulting_90pct and state.roadmap.get("steps"):
            state.roadmap["steps"] = [
                s for s in state.roadmap["steps"] if s["step_id"] != "eta_law_6_2025_election"
            ]
            state.roadmap["total_steps"] = len(state.roadmap["steps"])

        # Persist pending actions into PostgreSQL memory
        ready_steps = state.roadmap.get("ready_steps", [])
        if ready_steps:
            self.memory.write(
                user_id=state.user_id,
                case_id=state.case_id,
                category="pending_action",
                content=f"Next ready procedural steps: {', '.join(ready_steps)}",
                structured_data={
                    "ready_steps": ready_steps,
                    "replan_applied": state.roadmap.get("replan_applied", False),
                },
                confidence=0.95,
                verification_status="CONFIRMED",
            )

        return AgentMessage(
            sender=self.name,
            recipient="MainOrchestrator",
            message_type="ROADMAP_PLAN",
            payload={
                "total_steps": state.roadmap.get("total_steps", 0),
                "ready_steps": ready_steps,
                "blocked_steps": state.roadmap.get("blocked_steps", []),
                "replan_applied": state.roadmap.get("replan_applied", False),
                "replan_notes": state.roadmap.get("replan_notes", []),
                "checklist_items": state.checklist.get("total_items", 0),
            },
        )
