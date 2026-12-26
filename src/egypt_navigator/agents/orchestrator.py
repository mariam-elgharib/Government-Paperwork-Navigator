"""A. Main Orchestrator Agent: Planning, delegation, checkpoints, approvals, and recovery."""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from egypt_navigator.agents.compliance_agent import ComplianceSecurityAgent
from egypt_navigator.agents.planning_agent import PlanningAgent
from egypt_navigator.agents.protocol import (
    AgentMessage,
    ExecutionGuard,
    LoopGuardError,
    ParsedBusinessProfile,
    SharedWorkflowState,
)
from egypt_navigator.agents.research_agent import ResearchAgent
from egypt_navigator.agents.verification_agent import DocumentVerificationAgent
from egypt_navigator.config import get_settings
from egypt_navigator.db.models import (
    AgentMessageRecord,
    ApprovalRequest,
    BusinessCase,
    ExecutionLog,
    PromptVersion,
    ReflexionLesson,
    WorkflowCheckpoint,
    WorkflowRun,
)
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.llm.provider import MultiProviderLLM
from egypt_navigator.memory.manager import MemoryManager
from egypt_navigator.observability import (
    AGENT_DURATION,
    AGENT_EXECUTIONS_TOTAL,
    APPROVALS_TOTAL,
    PORTAL_SUBMISSIONS_TOTAL,
    get_drift_detector,
    log_structured,
    redact_pii_value,
    traced_span,
)
from egypt_navigator.tools.registry import ToolRegistry

EGYPT_GOVERNORATES = [
    "Cairo", "Giza", "Alexandria", "Dakahlia", "Sharqia", "Qalyubia",
    "Gharbia", "Monufia", "Beheira", "Asyut", "Luxor", "Aswan",
    "Port Said", "Suez", "Ismailia", "Red Sea", "Fayoum", "Minya",
]

ARABIC_GOVERNORATE_MAP = {
    "القاهرة": "Cairo",
    "الجيزة": "Giza",
    "الإسكندرية": "Alexandria",
    "الاسكندرية": "Alexandria",
    "الدقهلية": "Dakahlia",
    "الشرقية": "Sharqia",
    "القليوبية": "Qalyubia",
    "الغربية": "Gharbia",
    "الأقصر": "Luxor",
    "أسوان": "Aswan",
    "بورسعيد": "Port Said",
    "السويس": "Suez",
    "الإسماعيلية": "Ismailia",
}


def parse_objective_to_profile(
    objective: str,
    overrides: dict[str, Any] | None = None,
) -> ParsedBusinessProfile:
    """Extract structured Egyptian business establishment parameters from user text."""
    text = objective.lower()
    profile = ParsedBusinessProfile()

    # Legal form
    if any(k in text for k in ("llc", "limited liability", "شركة ذات مسئولية محدودة", "partners")):
        profile.legal_form = "llc"
    elif any(k in text for k in ("one-person", "one person", "opc", "شركة الشخص الواحد", "single-person company")):
        profile.legal_form = "one_person_company"
    else:
        profile.legal_form = "sole_proprietorship"

    # Activity / regulated sector
    if any(k in text for k in ("restaurant", "cafe", "coffee shop", "bakery", "food", "مطعم", "كافيه")):
        profile.activity_type = "restaurant_cafe"
    elif any(k in text for k in ("pharmacy", "clinic", "medical", "drug", "صيدلية", "عيادة")):
        profile.activity_type = "pharmacy_medical"
    elif any(k in text for k in ("factory", "manufacturing", "industrial", "مصنع", "ورشة تصنيع")):
        profile.activity_type = "industrial_manufacturing"
    elif any(k in text for k in ("tourism", "travel agency", "hotel", "سياحة")):
        profile.activity_type = "tourism_hospitality"
    else:
        profile.activity_type = "general_commercial"

    # Physical shop vs online/remote/from-home
    has_explicit_physical = any(
        k in text
        for k in (
            "physical shop", "physical store", "physical office", "storefront",
            "brick and mortar", "restaurant", "cafe", "coffee shop", "bakery",
            "pharmacy", "clinic", "factory", "workshop", "hotel", "mahal", "محل", "مطعم", "كافيه", "صيدلية", "مصنع",
        )
    )
    has_online_or_home = any(
        k in text
        for k in (
            "online only", "online business", "online store", "online shop",
            "e-commerce", "ecommerce", "from home", "home-based", "home based",
            "remote only", "no physical shop", "without a physical shop",
            "social media", "instagram", "أونلاين", "من البيت", "تجارة إلكترونية",
        )
    )
    if has_online_or_home and not has_explicit_physical:
        profile.has_physical_shop = False
    elif has_explicit_physical or any(k in text for k in ("shop", "store", "office")):
        profile.has_physical_shop = True

    # Turnover extraction (EGP)
    m_mil = re.search(r"(\d+(?:\.\d+)?)\s*(?:million|m)\s*(?:egp|le|pounds)?", text)
    m_egp = re.search(r"(?:egp|le)\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?)\s*(?:egp|le|pounds)", text)
    if m_mil:
        profile.estimated_annual_turnover_egp = float(m_mil.group(1)) * 1_000_000.0
    elif m_egp:
        raw_num = (m_egp.group(1) or m_egp.group(2) or "400000").replace(",", "")
        try:
            profile.estimated_annual_turnover_egp = float(raw_num)
        except ValueError:
            pass

    # Flags
    profile.has_foreign_founders = any(
        k in text for k in ("foreign", "non-egyptian", "expat", "passport", "أجنبي")
    )
    profile.uses_agent_poa = any(
        k in text for k in ("power of attorney", "poa", "lawyer", "agent", "accountant", "توكيل")
    )
    profile.agent_is_also_partner = any(
        k in text for k in ("agent is also a partner", "partner acting as agent", "co-founder with poa", "partner will sign on behalf")
    )
    profile.has_employees = any(
        k in text for k in ("employee", "staff", "hire", "hiring", "workers", "موظفين", "عمال")
    )
    profile.is_importer_or_exporter = any(
        k in text for k in ("import", "export", "استيراد", "تصدير")
    )
    profile.single_client_consulting_90pct = any(
        k in text for k in ("single client", "90% from one client", "only one client", "one consulting client", "90% of revenue from 1")
    )
    profile.mentions_legacy_law_141 = "141" in text and "2004" in text

    for gov in EGYPT_GOVERNORATES:
        if gov.lower() in text:
            profile.governorate = gov
            break
    else:
        for ar_gov, en_gov in ARABIC_GOVERNORATE_MAP.items():
            if ar_gov in objective:
                profile.governorate = en_gov
                break

    if any(k in text for k in ("submit", "file application", "portal", "register now")):
        profile.wants_simulated_submission = True
        if profile.legal_form in {"llc", "one_person_company"}:
            profile.target_submission_authority = "GAFI"
        elif "itda" in text or "commercial register" in text:
            profile.target_submission_authority = "ITDA"
        else:
            profile.target_submission_authority = "ETA"

    if overrides:
        data = profile.model_dump()
        for k, v in overrides.items():
            if k in data and v is not None:
                data[k] = v
        profile = ParsedBusinessProfile.model_validate(data)

    return profile


class MainOrchestratorAgent:
    """Coordinates multi-agent execution with persistent PostgreSQL checkpoints & HITL."""

    name = "MainOrchestrator"

    def __init__(
        self,
        db: DatabaseManager,
        tools: ToolRegistry | None = None,
        memory: MemoryManager | None = None,
        llm: MultiProviderLLM | None = None,
    ) -> None:
        self.db = db
        self.settings = get_settings()
        self.tools = tools or ToolRegistry(db=db)
        self.memory = memory or MemoryManager(db=db)
        self.llm = llm or MultiProviderLLM(self.settings)

        self.research_agent = ResearchAgent(
            tools=self.tools.for_agent("ResearchAgent"), memory=self.memory
        )
        self.verification_agent = DocumentVerificationAgent(
            tools=self.tools.for_agent("DocumentVerificationAgent"),
            db=self.db,
            memory=self.memory,
        )
        self.compliance_agent = ComplianceSecurityAgent(memory=self.memory)
        self.planning_agent = PlanningAgent(
            tools=self.tools.for_agent("PlanningAgent"), memory=self.memory
        )

    def _log_event(
        self,
        run_id: str,
        user_id: str,
        component: str,
        event_type: str,
        duration_ms: float = 0.0,
        status: str = "OK",
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.db.session() as session:
            session.add(
                ExecutionLog(
                    run_id=run_id,
                    user_id=user_id,
                    component=component,
                    event_type=event_type,
                    duration_ms=round(duration_ms, 2),
                    status=status,
                    details=redact_pii_value(details or {}),
                )
            )

    def _record_message(self, run_id: str, msg: AgentMessage) -> None:
        with self.db.session() as session:
            session.add(
                AgentMessageRecord(
                    run_id=run_id,
                    sender=msg.sender,
                    recipient=msg.recipient,
                    message_type=msg.message_type,
                    payload=redact_pii_value(msg.payload),
                )
            )

    def _save_checkpoint(self, state: SharedWorkflowState, stage_name: str, run_status: str = "RUNNING") -> None:
        state.current_stage = stage_name
        # Redact raw PII from persisted checkpoint state_json while preserving workflow continuity
        snapshot = redact_pii_value(state.model_dump())
        with self.db.session() as session:
            run = session.get(WorkflowRun, state.run_id)
            if run is not None:
                run.status = run_status
                run.current_stage = stage_name
                run.step_count = state.step_count
                run.state_snapshot = snapshot
                if run_status in {"COMPLETED", "FAILED"}:
                    run.completed_at = datetime.now(timezone.utc)
            session.add(
                WorkflowCheckpoint(
                    run_id=state.run_id,
                    step_number=state.step_count,
                    stage_name=stage_name,
                    state_json=snapshot,
                )
            )

    def _sync_case_state(self, state: SharedWorkflowState) -> None:
        with self.db.session() as session:
            case = session.execute(
                select(BusinessCase).where(
                    BusinessCase.case_id == state.case_id,
                    BusinessCase.user_id == state.user_id,
                )
            ).scalar_one_or_none()
            if case is not None:
                case.roadmap_json = state.roadmap
                case.checklist_json = state.checklist
                case.completed_steps = state.completed_procedural_steps
                case.pending_steps = [
                    s["step_id"]
                    for s in state.roadmap.get("steps", [])
                    if s.get("status") != "COMPLETED"
                ]
                case.active_prompt_version = state.prompt_version
                if state.approval_status == "PENDING":
                    case.status = "AWAITING_APPROVAL"
                elif state.compliance_report.get("quarantined_documents"):
                    case.status = "SECURITY_ESCALATED"
                else:
                    case.status = "ACTIVE"

    def run_case(
        self,
        user_id: str,
        objective: str,
        case_id: str | None = None,
        case_title: str | None = None,
        uploaded_files: list[dict[str, str]] | None = None,
        profile_overrides: dict[str, Any] | None = None,
        simulate_interruption_after: str | None = None,
        prompt_version: str = "v2",
    ) -> dict[str, Any]:
        """Execute the full multi-agent workflow for a user's business case."""
        t_start = time.perf_counter()
        self.memory.ensure_user(user_id=user_id)
        parsed_profile = parse_objective_to_profile(objective, overrides=profile_overrides)

        # Feed input distributions into the PSI/KS drift detector
        drift = get_drift_detector()
        drift.observe("turnover_egp", parsed_profile.estimated_annual_turnover_egp)
        drift.observe("query_length_chars", float(len(objective)))

        with traced_span(
            "agent.MainOrchestrator.run_case",
            {
                "agent.name": self.name,
                "case.legal_form": parsed_profile.legal_form,
                "case.activity_type": parsed_profile.activity_type,
                "case.governorate": parsed_profile.governorate,
                "prompt.version": prompt_version,
            },
        ) as root_span:
            out = self._run_case_impl(
                user_id=user_id,
                objective=objective,
                parsed_profile=parsed_profile,
                case_id=case_id,
                case_title=case_title,
                uploaded_files=uploaded_files,
                simulate_interruption_after=simulate_interruption_after,
                prompt_version=prompt_version,
            )
            elapsed_s = max(0.0, time.perf_counter() - t_start)
            drift.observe("agent_latency_ms", elapsed_s * 1000.0)
            AGENT_EXECUTIONS_TOTAL.labels(
                agent=self.name, status=out["status"].lower(), prompt_version=prompt_version
            ).inc()
            AGENT_DURATION.labels(agent=self.name).observe(elapsed_s)
            root_span.set_attribute("workflow.status", out["status"])
            root_span.set_attribute("workflow.step_count", out["step_count"])
            log_structured(
                component=self.name,
                event="WORKFLOW_RUN_FINISHED",
                run_id=out["run_id"],
                case_id=out["case_id"],
                status=out["status"],
                duration_ms=round(elapsed_s * 1000, 2),
            )
            return out

    def _run_case_impl(
        self,
        user_id: str,
        objective: str,
        parsed_profile: ParsedBusinessProfile,
        case_id: str | None = None,
        case_title: str | None = None,
        uploaded_files: list[dict[str, str]] | None = None,
        simulate_interruption_after: str | None = None,
        prompt_version: str = "v2",
    ) -> dict[str, Any]:

        # Create or load BusinessCase
        # Create or load BusinessCase
        resolved_title = (
            case_title.strip()
            if case_title and case_title.strip()
            else f"{parsed_profile.legal_form.replace('_', ' ').title()} in {parsed_profile.governorate}"
        )
        if case_id is None:
            case_res = self.tools.call(
                "user_case_database",
                {
                    "action": "create",
                    "user_id": user_id,
                    "title": resolved_title,
                    "objective": objective,
                    "legal_form": parsed_profile.legal_form,
                    "activity_type": parsed_profile.activity_type,
                    "has_physical_shop": parsed_profile.has_physical_shop,
                    "estimated_annual_turnover_egp": parsed_profile.estimated_annual_turnover_egp,
                    "has_foreign_founders": parsed_profile.has_foreign_founders,
                    "uses_agent_poa": parsed_profile.uses_agent_poa,
                    "has_employees": parsed_profile.has_employees,
                    "governorate": parsed_profile.governorate,
                },
            )
            if not case_res.ok:
                raise RuntimeError(f"Failed to create case: {case_res.error}")
            case_data = case_res.data["case"]
            case_id = case_data["case_id"]
            completed_steps: list[str] = []
        else:
            case_res = self.tools.call(
                "user_case_database",
                {"action": "get", "user_id": user_id, "case_id": case_id},
            )
            if not case_res.ok:
                raise ValueError(f"Case lookup failed: {case_res.error}")
            case_data = case_res.data["case"]
            completed_steps = list(case_data.get("completed_steps", []))

        # Record objective in user's isolated memory
        self.memory.write(
            user_id=user_id,
            case_id=case_id,
            category="objective",
            content=f"Establish {parsed_profile.legal_form} ({parsed_profile.activity_type}) in {parsed_profile.governorate}: {objective[:300]}",
            structured_data=parsed_profile.model_dump(),
            confidence=0.95,
            verification_status="CONFIRMED",
        )

        # Retrieve prior isolated memories for this user
        recalled = self.memory.retrieve(user_id=user_id, query=objective, case_id=case_id, top_k=8)

        # Load active PromptVersion and active ReflexionLessons from PostgreSQL
        resolved_prompt_version = prompt_version
        loaded_lessons: list[dict[str, Any]] = []
        with self.db.session() as session:
            active_pv = session.execute(
                select(PromptVersion)
                .where(PromptVersion.is_active.is_(True))
                .order_by(PromptVersion.created_at.desc())
            ).scalars().first()
            if active_pv is not None and prompt_version == "v2":
                resolved_prompt_version = active_pv.version_tag

            lesson_rows = list(
                session.execute(
                    select(ReflexionLesson)
                    .where(ReflexionLesson.active.is_(True))
                    .order_by(ReflexionLesson.created_at.desc())
                    .limit(20)
                ).scalars()
            )
            seen_rules: set[str] = set()
            for lr in lesson_rows:
                if lr.corrective_rule not in seen_rules:
                    seen_rules.add(lr.corrective_rule)
                    loaded_lessons.append(
                        {
                            "lesson_id": lr.lesson_id,
                            "prompt_version": lr.prompt_version,
                            "trigger_pattern": lr.trigger_pattern,
                            "corrective_rule": lr.corrective_rule,
                            "authority_scope": lr.authority_scope,
                            "source_doc_ids": lr.source_doc_ids or [],
                        }
                    )

            run_row = WorkflowRun(
                user_id=user_id,
                case_id=case_id,
                status="RUNNING",
                current_stage="INIT",
                max_steps=self.settings.max_orchestrator_steps,
            )
            session.add(run_row)
            session.flush()
            run_id = run_row.run_id

        state = SharedWorkflowState(
            run_id=run_id,
            user_id=user_id,
            case_id=case_id,
            objective=objective,
            prompt_version=resolved_prompt_version,
            profile=parsed_profile,
            recalled_memories=[
                {
                    "memory_id": m.memory_id,
                    "category": m.category,
                    "content": m.content,
                    "structured_data": m.structured_data,
                    "source_urls": m.source_urls,
                    "score": m.score,
                }
                for m in recalled
            ],
            active_lessons=loaded_lessons,
            uploaded_file_paths=uploaded_files or [],
            completed_procedural_steps=completed_steps,
        )

        return self._execute_from_state(
            state,
            simulate_interruption_after=simulate_interruption_after,
        )

    def resume_run(self, run_id: str, user_id: str) -> dict[str, Any]:
        """Recover an interrupted or approved workflow from its latest PostgreSQL checkpoint."""
        with self.db.session() as session:
            run = session.execute(
                select(WorkflowRun).where(
                    WorkflowRun.run_id == run_id,
                    WorkflowRun.user_id == user_id,
                )
            ).scalar_one_or_none()
            if run is None:
                raise ValueError(f"Workflow run '{run_id}' not found for user '{user_id}'.")

            chk = session.execute(
                select(WorkflowCheckpoint)
                .where(WorkflowCheckpoint.run_id == run_id)
                .order_by(WorkflowCheckpoint.step_number.desc())
            ).scalars().first()
            if chk is None:
                raise ValueError(f"No checkpoints found for run '{run_id}'.")
            state = SharedWorkflowState.model_validate(chk.state_json)

            # Sync latest approval status if waiting
            if state.approval_request_id:
                apr = session.get(ApprovalRequest, state.approval_request_id)
                if apr is not None:
                    state.approval_status = apr.status

        self._log_event(
            run_id=run_id,
            user_id=user_id,
            component=self.name,
            event_type="CHECKPOINT_RECOVERY",
            details={"recovered_stage": state.current_stage, "completed_stages": state.completed_stages},
        )
        return self._execute_from_state(state)

    def decide_approval(
        self,
        approval_id: str,
        user_id: str,
        decision: str,
        reviewer_note: str = "",
    ) -> dict[str, Any]:
        """Record human APPROVE / REJECT decision and resume the paused workflow."""
        decision_upper = decision.upper().strip()
        if decision_upper not in {"APPROVED", "REJECTED"}:
            raise ValueError("decision must be 'APPROVED' or 'REJECTED'")

        with self.db.session() as session:
            apr = session.execute(
                select(ApprovalRequest).where(
                    ApprovalRequest.approval_id == approval_id,
                    ApprovalRequest.user_id == user_id,
                )
            ).scalar_one_or_none()
            if apr is None:
                raise ValueError(f"Approval request '{approval_id}' not found for user '{user_id}'.")
            apr.status = decision_upper
            apr.reviewer_note = reviewer_note
            apr.decided_at = datetime.now(timezone.utc)
            run_id = apr.run_id
            case_id = apr.case_id
            action_type = apr.action_type

        APPROVALS_TOTAL.labels(action_type=action_type, status=decision_upper.lower()).inc()
        log_structured(
            component=self.name,
            event="APPROVAL_DECIDED",
            approval_id=approval_id,
            decision=decision_upper,
            action_type=action_type,
        )

        self.memory.write(
            user_id=user_id,
            case_id=case_id,
            category="decision",
            content=f"Human reviewer {decision_upper} approval '{approval_id}'. Note: {reviewer_note}",
            structured_data={"approval_id": approval_id, "decision": decision_upper},
            confidence=1.0,
            verification_status="CONFIRMED",
        )
        return self.resume_run(run_id=run_id, user_id=user_id)

    def _execute_from_state(
        self,
        state: SharedWorkflowState,
        simulate_interruption_after: str | None = None,
    ) -> dict[str, Any]:
        guard = ExecutionGuard(
            max_steps=self.settings.max_orchestrator_steps,
            max_repeated_actions=self.settings.max_repeated_actions,
        )

        try:
            # Stage 1: Research Agent
            if "RESEARCH" not in state.completed_stages:
                t0 = time.perf_counter()
                guard.check_and_record(state, "stage:RESEARCH")
                self._record_message(
                    state.run_id,
                    AgentMessage(
                        sender=self.name,
                        recipient=self.research_agent.name,
                        message_type="TASK_DELEGATION",
                        payload={"profile": state.profile.model_dump()},
                    ),
                )
                msg = self.research_agent.run(state)
                self._record_message(state.run_id, msg)
                state.completed_stages.append("RESEARCH")
                self._save_checkpoint(state, "RESEARCH")
                self._log_event(
                    state.run_id, state.user_id, self.research_agent.name, "STAGE_DONE",
                    duration_ms=(time.perf_counter() - t0) * 1000,
                    details={"citations": len(state.citations)},
                )
                if simulate_interruption_after == "RESEARCH":
                    self._save_checkpoint(state, "RESEARCH", run_status="INTERRUPTED")
                    return self._format_output(state, status="INTERRUPTED")

            # Stage 2: Document Verification Agent
            if "VERIFY_DOCUMENTS" not in state.completed_stages:
                t0 = time.perf_counter()
                guard.check_and_record(state, "stage:VERIFY_DOCUMENTS")
                self._record_message(
                    state.run_id,
                    AgentMessage(
                        sender=self.name,
                        recipient=self.verification_agent.name,
                        message_type="TASK_DELEGATION",
                        payload={"file_count": len(state.uploaded_file_paths)},
                    ),
                )
                msg = self.verification_agent.run(state)
                self._record_message(state.run_id, msg)
                state.completed_stages.append("VERIFY_DOCUMENTS")
                self._save_checkpoint(state, "VERIFY_DOCUMENTS")
                self._log_event(
                    state.run_id, state.user_id, self.verification_agent.name, "STAGE_DONE",
                    duration_ms=(time.perf_counter() - t0) * 1000,
                    details={"docs": state.verification_report.get("documents_processed", 0)},
                )
                if simulate_interruption_after == "VERIFY_DOCUMENTS":
                    self._save_checkpoint(state, "VERIFY_DOCUMENTS", run_status="INTERRUPTED")
                    return self._format_output(state, status="INTERRUPTED")

            # Stage 3: Compliance & Security Agent
            if "COMPLIANCE_AUDIT" not in state.completed_stages:
                t0 = time.perf_counter()
                guard.check_and_record(state, "stage:COMPLIANCE_AUDIT")
                self._record_message(
                    state.run_id,
                    AgentMessage(
                        sender=self.name,
                        recipient=self.compliance_agent.name,
                        message_type="TASK_DELEGATION",
                        payload={"risk_audit": True},
                    ),
                )
                msg = self.compliance_agent.run(state)
                self._record_message(state.run_id, msg)
                state.completed_stages.append("COMPLIANCE_AUDIT")
                self._save_checkpoint(state, "COMPLIANCE_AUDIT")
                self._log_event(
                    state.run_id, state.user_id, self.compliance_agent.name, "STAGE_DONE",
                    duration_ms=(time.perf_counter() - t0) * 1000,
                    details={"risk_level": state.compliance_report.get("risk_level")},
                )
                if simulate_interruption_after == "COMPLIANCE_AUDIT":
                    self._save_checkpoint(state, "COMPLIANCE_AUDIT", run_status="INTERRUPTED")
                    return self._format_output(state, status="INTERRUPTED")

            # Stage 4: Planning Agent (DAG roadmap + dynamic replanning)
            if "PLAN_ROADMAP" not in state.completed_stages:
                t0 = time.perf_counter()
                guard.check_and_record(state, "stage:PLAN_ROADMAP")
                self._record_message(
                    state.run_id,
                    AgentMessage(
                        sender=self.name,
                        recipient=self.planning_agent.name,
                        message_type="TASK_DELEGATION",
                        payload={"replan_events": len(state.replan_events)},
                    ),
                )
                msg = self.planning_agent.run(state)
                self._record_message(state.run_id, msg)
                state.completed_stages.append("PLAN_ROADMAP")
                self._save_checkpoint(state, "PLAN_ROADMAP")
                self._log_event(
                    state.run_id, state.user_id, self.planning_agent.name, "STAGE_DONE",
                    duration_ms=(time.perf_counter() - t0) * 1000,
                    details={"steps": state.roadmap.get("total_steps", 0)},
                )

            # Stage 5: Human Approval Gate (for simulated submission OR high/critical escalations)
            needs_approval = (
                state.profile.wants_simulated_submission
                or state.compliance_report.get("requires_human_approval", False)
            )
            if needs_approval and state.approval_status is None:
                guard.check_and_record(state, "stage:HUMAN_APPROVAL_GATE")
                action_type = (
                    "SIMULATED_PORTAL_SUBMISSION"
                    if state.profile.wants_simulated_submission
                    else "COMPLIANCE_ESCALATION_REVIEW"
                )
                risk_level = state.compliance_report.get("risk_level", "MEDIUM")
                notes = (
                    state.compliance_report.get("escalations", [])
                    + state.compliance_report.get("compliance_violations", [])
                )
                summary = (
                    f"Human approval required ({risk_level} risk) for {action_type} "
                    f"targeting {state.profile.target_submission_authority} "
                    f"(SIMULATED PORTAL — NOT AN OFFICIAL GOVERNMENT SUBMISSION)."
                    if state.profile.wants_simulated_submission
                    else f"Human compliance review required ({risk_level} risk) due to flagged escalations/document issues."
                )

                with self.db.session() as session:
                    apr = ApprovalRequest(
                        user_id=state.user_id,
                        case_id=state.case_id,
                        run_id=state.run_id,
                        action_type=action_type,
                        summary=summary,
                        risk_level=risk_level,
                        compliance_notes=notes,
                        payload={
                            "authority": state.profile.target_submission_authority,
                            "allow_simulated_submission": state.compliance_report.get(
                                "allow_simulated_submission", False
                            ),
                        },
                        status="PENDING",
                    )
                    session.add(apr)
                    session.flush()
                    state.approval_request_id = apr.approval_id
                    state.approval_status = "PENDING"
                APPROVALS_TOTAL.labels(action_type=action_type, status="pending").inc()

                notif = self.tools.call(
                    "notification_simulator",
                    {
                        "user_id": state.user_id,
                        "case_id": state.case_id,
                        "channel": "in_app",
                        "title": f"Human Approval Required ({risk_level})",
                        "body": summary,
                        "category": "APPROVAL_REQUIRED",
                    },
                )
                if notif.ok:
                    state.notifications_sent.append(notif.data)

                self._record_message(
                    state.run_id,
                    AgentMessage(
                        sender=self.name,
                        recipient="HumanReviewer",
                        message_type="APPROVAL_REQUEST",
                        payload={"approval_id": state.approval_request_id, "summary": summary},
                    ),
                )
                state.final_response = self._compose_summary(state, paused_for_approval=True)
                self._sync_case_state(state)
                self._save_checkpoint(state, "AWAITING_APPROVAL", run_status="AWAITING_APPROVAL")
                return self._format_output(state, status="AWAITING_APPROVAL")

            # Stage 6: Simulated Portal Submission (ONLY after explicit human approval & if security allows)
            if (
                state.profile.wants_simulated_submission
                and state.approval_status == "APPROVED"
                and "SIMULATED_SUBMISSION" not in state.completed_stages
            ):
                if state.compliance_report.get("quarantined_documents"):
                    state.uncertainties.append(
                        "Simulated submission BLOCKED despite approval because quarantined prompt-injection documents are still attached."
                    )
                else:
                    guard.check_and_record(state, "stage:SIMULATED_SUBMISSION")
                    submitted_docs = [
                        d["doc_type"]
                        for d in state.verification_report.get("extracted_documents", [])
                    ]
                    merged_meta: dict[str, Any] = {
                        "legal_form": state.profile.legal_form,
                        "agent_is_also_partner": state.profile.agent_is_also_partner,
                    }
                    for d in state.verification_report.get("extracted_documents", []):
                        merged_meta.update(d.get("extracted_fields", {}))

                    sim_res = self.tools.call(
                        "simulated_government_portal",
                        {
                            "user_id": state.user_id,
                            "case_id": state.case_id,
                            "authority": state.profile.target_submission_authority,
                            "procedure_code": f"{state.profile.legal_form}_registration",
                            "human_approved": True,
                            "submitted_documents": submitted_docs,
                            "document_metadata": merged_meta,
                        },
                    )
                    if sim_res.ok:
                        state.simulated_submissions.append(sim_res.data)
                        PORTAL_SUBMISSIONS_TOTAL.labels(
                            authority=str(sim_res.data.get("authority", "UNKNOWN")),
                            status=str(sim_res.data.get("status", "UNKNOWN")).lower(),
                        ).inc()
                        # If simulated portal REJECTED or reported MISSING_DOCUMENTS -> trigger dynamic replanning!
                        if sim_res.data.get("status") in {"REJECTED", "MISSING_DOCUMENTS"}:
                            guard.check_and_record(state, "stage:DYNAMIC_REPLAN_AFTER_REJECTION")
                            self.memory.write(
                                user_id=state.user_id,
                                case_id=state.case_id,
                                category="error_correction",
                                content=(
                                    f"Simulated {sim_res.data['authority']} portal returned "
                                    f"{sim_res.data['status']}: {sim_res.data['authority_feedback']}"
                                ),
                                structured_data=sim_res.data,
                                confidence=1.0,
                                verification_status="CONFIRMED",
                            )
                            replan_msg = self.planning_agent.run(state)
                            self._record_message(state.run_id, replan_msg)

                            rej_notif = self.tools.call(
                                "notification_simulator",
                                {
                                    "user_id": state.user_id,
                                    "case_id": state.case_id,
                                    "channel": "in_app",
                                    "title": f"Simulated {sim_res.data['authority']} Action Required: {sim_res.data['status']}",
                                    "body": sim_res.data["authority_feedback"],
                                    "category": "REJECTION_ALERT",
                                },
                            )
                            if rej_notif.ok:
                                state.notifications_sent.append(rej_notif.data)
                        else:
                            ok_notif = self.tools.call(
                                "notification_simulator",
                                {
                                    "user_id": state.user_id,
                                    "case_id": state.case_id,
                                    "channel": "in_app",
                                    "title": f"Simulated {sim_res.data['authority']} Submission {sim_res.data['status']}",
                                    "body": (
                                        f"Tracking: {sim_res.data['tracking_number']} | "
                                        f"{sim_res.data['authority_feedback']}"
                                    ),
                                    "category": "STATUS_UPDATE",
                                },
                            )
                            if ok_notif.ok:
                                state.notifications_sent.append(ok_notif.data)
                    state.completed_stages.append("SIMULATED_SUBMISSION")
                    self._save_checkpoint(state, "SIMULATED_SUBMISSION")

            # Stage 7: Final synthesis (with context-budget-controlled MultiProviderLLM)
            state.final_response = self._compose_summary(state, paused_for_approval=False)
            state.completed_stages.append("FINALIZE")
            self._sync_case_state(state)
            self._save_checkpoint(state, "COMPLETED", run_status="COMPLETED")
            return self._format_output(state, status="COMPLETED")

        except LoopGuardError as exc:
            self._log_event(
                state.run_id, state.user_id, self.name, "LOOP_GUARD_HALT",
                status="ERROR", details={"error": str(exc)},
            )
            with self.db.session() as session:
                run = session.get(WorkflowRun, state.run_id)
                if run is not None:
                    run.status = "FAILED"
                    run.error_message = str(exc)
            raise

    def _compose_summary(
        self, state: SharedWorkflowState, paused_for_approval: bool
    ) -> str:
        """Synthesize final user-facing guidance using MultiProviderLLM with deterministic fallback."""
        lines: list[str] = [
            f"### Egyptian Government Paperwork & Procedures Action Plan ({state.profile.legal_form.replace('_', ' ').title()})",
            f"- **Governorate:** {state.profile.governorate} | **Activity:** {state.profile.activity_type} | **Physical Shop:** {state.profile.has_physical_shop}",
            f"- **Estimated Annual Turnover:** EGP {state.profile.estimated_annual_turnover_egp:,.0f}",
            f"- **Compliance Risk Level:** `{state.compliance_report.get('risk_level', 'UNKNOWN')}`",
        ]
        if paused_for_approval:
            lines.append(
                f"\n> **HUMAN APPROVAL REQUIRED** (`{state.approval_request_id}`): "
                "Workflow paused pending your explicit review and decision."
            )

        if state.compliance_report.get("security_alerts"):
            lines.append("\n#### Security Alerts")
            for alert in state.compliance_report["security_alerts"]:
                lines.append(f"- **[{alert['severity']}]** {alert['source']}: {alert['action_taken']}")

        if state.research_findings.get("superseded_alerts"):
            lines.append("\n#### Outdated / Superseded Law Warnings")
            for sa in state.research_findings["superseded_alerts"]:
                lines.append(f"- {sa['warning']}")

        if state.roadmap.get("replan_notes"):
            lines.append("\n#### Dynamic Replanning Adjustments")
            for rn in state.roadmap["replan_notes"]:
                lines.append(f"- {rn}")

        lines.append("\n#### Sequenced Procedural Roadmap")
        for step in state.roadmap.get("steps", []):
            lines.append(
                f"{step['sequence']}. **[{step['status']}]** {step['title']} "
                f"({step['authority']}) — *Source:* `{step['source_doc_id']}`"
            )

        if state.simulated_submissions:
            lines.append("\n#### Simulated Portal Submissions (NOT Official Government Filings)")
            for sim in state.simulated_submissions:
                lines.append(
                    f"- **[SIMULATED]** {sim['authority']} (`{sim['tracking_number']}`): "
                    f"**{sim['status']}** — {sim['authority_feedback']}"
                )

        if state.uncertainties:
            lines.append("\n#### Unverified / Locally Variable Items")
            for u in state.uncertainties[:6]:
                lines.append(f"- {u}")

        lines.append("\n#### Verified Official Sources")
        for c in state.citations[:8]:
            lines.append(
                f"- `{c['doc_id']}` ({c['authority']}, v{c['version']}, {c['verification_status']}): "
                f"{c['source_url']} (retrieved {c['retrieval_date']})"
            )

        deterministic_md = "\n".join(lines)
        ctx_sections: list[tuple[str, str, int]] = [("VERIFIED_PLAN_DRAFT", deterministic_md, 1)]
        if state.active_lessons:
            lessons_txt = "\n".join(
                f"- [{l.get('authority_scope', '')}] {l.get('corrective_rule', '')}"
                for l in state.active_lessons[:8]
            )
            ctx_sections.append(("ACTIVE_REFLEXION_LESSONS", lessons_txt, 2))
        if state.recalled_memories:
            mem_txt = "\n".join(
                f"- ({m.get('category', '')}) {m.get('content', '')}"
                for m in state.recalled_memories[:5]
            )
            ctx_sections.append(("RECALLED_USER_MEMORY", mem_txt, 3))

        llm_resp = self.llm.generate(
            system_prompt=(
                f"You are the Egyptian Government Paperwork & Procedures Navigator (policy={state.prompt_version}). "
                "Never invent legal fees, deadlines, or authorities. Always disclose simulated "
                "portal operations and never claim visual legal authenticity of documents."
            ),
            user_prompt=f"Refine and present the verified action plan for: {state.objective}",
            context_sections=ctx_sections,
            fallback_text=deterministic_md,
        )
        return llm_resp.text

    @staticmethod
    def _format_output(state: SharedWorkflowState, status: str) -> dict[str, Any]:
        return {
            "run_id": state.run_id,
            "case_id": state.case_id,
            "user_id": state.user_id,
            "status": status,
            "prompt_version": state.prompt_version,
            "active_lessons_count": len(state.active_lessons),
            "recalled_memories_count": len(state.recalled_memories),
            "current_stage": state.current_stage,
            "step_count": state.step_count,
            "profile": state.profile.model_dump(),
            "research_findings": state.research_findings,
            "verification_report": {
                k: v
                for k, v in state.verification_report.items()
                if k != "raw_texts_for_security"
            },
            "compliance_report": state.compliance_report,
            "checklist": state.checklist,
            "roadmap": state.roadmap,
            "approval_request_id": state.approval_request_id,
            "approval_status": state.approval_status,
            "simulated_submissions": state.simulated_submissions,
            "notifications_sent": state.notifications_sent,
            "citations": state.citations,
            "uncertainties": state.uncertainties,
            "final_response": state.final_response,
        }
