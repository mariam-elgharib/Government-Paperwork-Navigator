"""Structured inter-agent messaging protocol, shared workflow state, and execution guards."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class AgentMessage(BaseModel):
    """Structured message exchanged between specialized agents."""

    message_id: str = Field(default_factory=lambda: f"msg_{uuid4().hex[:10]}")
    sender: str
    recipient: str
    message_type: str = Field(
        description="TASK_DELEGATION, RESEARCH_REPORT, VERIFICATION_REPORT, COMPLIANCE_REPORT, ROADMAP_PLAN, REPLAN_TRIGGER, APPROVAL_REQUEST, ERROR"
    )
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class ParsedBusinessProfile(BaseModel):
    """Normalized small-business parameters extracted from user goal & case."""

    legal_form: str = "sole_proprietorship"
    activity_type: str = "general_commercial"
    has_physical_shop: bool = True
    estimated_annual_turnover_egp: float = 400_000.0
    has_foreign_founders: bool = False
    uses_agent_poa: bool = False
    agent_is_also_partner: bool = False
    has_employees: bool = False
    is_importer_or_exporter: bool = False
    single_client_consulting_90pct: bool = False
    mentions_legacy_law_141: bool = False
    governorate: str = "Cairo"
    wants_simulated_submission: bool = False
    target_submission_authority: str = "ETA"


class SharedWorkflowState(BaseModel):
    """Persistent shared state passed across agents and checkpointed to PostgreSQL."""

    run_id: str
    user_id: str
    case_id: str
    objective: str
    prompt_version: str = "v2"
    current_stage: str = "INIT"
    completed_stages: list[str] = Field(default_factory=list)
    step_count: int = 0
    action_history: list[str] = Field(default_factory=list)

    profile: ParsedBusinessProfile = Field(default_factory=ParsedBusinessProfile)
    recalled_memories: list[dict[str, Any]] = Field(default_factory=list)
    active_lessons: list[dict[str, Any]] = Field(default_factory=list)

    uploaded_file_paths: list[dict[str, str]] = Field(default_factory=list)
    completed_procedural_steps: list[str] = Field(default_factory=list)

    research_findings: dict[str, Any] = Field(default_factory=dict)
    verification_report: dict[str, Any] = Field(default_factory=dict)
    compliance_report: dict[str, Any] = Field(default_factory=dict)
    checklist: dict[str, Any] = Field(default_factory=dict)
    roadmap: dict[str, Any] = Field(default_factory=dict)

    replan_events: list[dict[str, Any]] = Field(default_factory=list)
    approval_request_id: str | None = None
    approval_status: str | None = None
    simulated_submissions: list[dict[str, Any]] = Field(default_factory=list)
    notifications_sent: list[dict[str, Any]] = Field(default_factory=list)

    citations: list[dict[str, Any]] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    final_response: str = ""


class LoopGuardError(RuntimeError):
    """Raised when the orchestrator detects an infinite loop or exceeds max steps."""


class ExecutionGuard:
    """Enforces max_steps and repeated-action loop prevention."""

    def __init__(self, max_steps: int = 14, max_repeated_actions: int = 2) -> None:
        self.max_steps = max_steps
        self.max_repeated_actions = max_repeated_actions

    def check_and_record(self, state: SharedWorkflowState, action_key: str) -> None:
        if state.step_count >= self.max_steps:
            raise LoopGuardError(
                f"Execution step limit reached ({state.step_count}/{self.max_steps}). Halting safely."
            )
        repeats = state.action_history.count(action_key)
        if repeats >= self.max_repeated_actions:
            raise LoopGuardError(
                f"Loop guard triggered: action '{action_key}' repeated {repeats + 1} times."
            )
        state.step_count += 1
        state.action_history.append(action_key)
