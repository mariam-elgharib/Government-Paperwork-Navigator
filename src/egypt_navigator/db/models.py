"""SQLAlchemy 2.0 PostgreSQL models for persistent memory, workflows, and audit logs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class Base(DeclarativeBase):
    """Declarative base for all PostgreSQL tables."""


class UserProfile(Base):
    __tablename__ = "user_profiles"

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(160), default="Citizen User")
    nationality: Mapped[str] = mapped_column(String(64), default="Egyptian")
    preferred_language: Mapped[str] = mapped_column(String(16), default="en")
    preferences: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class BusinessCase(Base):
    __tablename__ = "business_cases"

    case_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("case")
    )
    user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("user_profiles.user_id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(240))
    objective: Mapped[str] = mapped_column(Text)
    legal_form: Mapped[str] = mapped_column(String(64), default="sole_proprietorship")
    activity_type: Mapped[str] = mapped_column(String(120), default="general_commercial")
    has_physical_shop: Mapped[bool] = mapped_column(Boolean, default=True)
    estimated_annual_turnover_egp: Mapped[float] = mapped_column(Float, default=400000.0)
    has_foreign_founders: Mapped[bool] = mapped_column(Boolean, default=False)
    uses_agent_poa: Mapped[bool] = mapped_column(Boolean, default=False)
    has_employees: Mapped[bool] = mapped_column(Boolean, default=False)
    governorate: Mapped[str] = mapped_column(String(80), default="Cairo")
    status: Mapped[str] = mapped_column(String(40), default="OPEN")
    roadmap_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    checklist_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    completed_steps: Mapped[list[str]] = mapped_column(JSON, default=list)
    pending_steps: Mapped[list[str]] = mapped_column(JSON, default=list)
    active_prompt_version: Mapped[str] = mapped_column(String(40), default="v2")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class MemoryEntry(Base):
    """Per-user isolated persistent memory with write/TTL policies and source attribution."""

    __tablename__ = "memory_entries"
    __table_args__ = (
        Index("ix_memory_user_category", "user_id", "category"),
        Index("ix_memory_user_expires", "user_id", "expires_at"),
    )

    memory_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("mem")
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    category: Mapped[str] = mapped_column(String(48), index=True)
    content: Mapped[str] = mapped_column(Text)
    structured_data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source_urls: Mapped[list[str]] = mapped_column(JSON, default=list)
    source_doc_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    verification_status: Mapped[str] = mapped_column(String(32), default="CONFIRMED")
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UploadedDocument(Base):
    __tablename__ = "uploaded_documents"

    doc_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("doc")
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[str] = mapped_column(Text)
    doc_type: Mapped[str] = mapped_column(String(64))
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    extracted_fields: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    raw_text_excerpt: Mapped[str] = mapped_column(Text, default="")
    missing_fields: Mapped[list[str]] = mapped_column(JSON, default=list)
    inconsistencies: Mapped[list[str]] = mapped_column(JSON, default=list)
    security_flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    verification_status: Mapped[str] = mapped_column(String(40), default="PENDING")
    authenticity_disclaimer: Mapped[str] = mapped_column(
        Text,
        default=(
            "Automated text/field completeness check only. Visual or textual inspection "
            "CANNOT verify legal authenticity or official government validity."
        ),
    )
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    run_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("run")
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32), default="RUNNING")
    current_stage: Mapped[str] = mapped_column(String(64), default="INIT")
    step_count: Mapped[int] = mapped_column(Integer, default=0)
    max_steps: Mapped[int] = mapped_column(Integer, default=14)
    state_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class WorkflowCheckpoint(Base):
    __tablename__ = "workflow_checkpoints"

    checkpoint_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("chk")
    )
    run_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workflow_runs.run_id", ondelete="CASCADE"), index=True
    )
    step_number: Mapped[int] = mapped_column(Integer)
    stage_name: Mapped[str] = mapped_column(String(64))
    state_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentMessageRecord(Base):
    __tablename__ = "agent_messages"

    message_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("msg")
    )
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    sender: Mapped[str] = mapped_column(String(64))
    recipient: Mapped[str] = mapped_column(String(64))
    message_type: Mapped[str] = mapped_column(String(48))
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    approval_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("apr")
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    action_type: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(Text)
    risk_level: Mapped[str] = mapped_column(String(24), default="MEDIUM")
    compliance_notes: Mapped[list[str]] = mapped_column(JSON, default=list)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="PENDING")
    reviewer_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class SimulatedApplication(Base):
    __tablename__ = "simulated_applications"

    app_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("simapp")
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    authority: Mapped[str] = mapped_column(String(64))
    portal_name: Mapped[str] = mapped_column(String(120))
    procedure_code: Mapped[str] = mapped_column(String(64))
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(32), default="SUBMITTED")
    submitted_payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    authority_feedback: Mapped[str] = mapped_column(Text, default="")
    tracking_number: Mapped[str] = mapped_column(String(64), index=True)
    next_deadline: Mapped[str | None] = mapped_column(String(32), nullable=True)
    renewal_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class NotificationRecord(Base):
    __tablename__ = "notifications"

    notification_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("notif")
    )
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    case_id: Mapped[str] = mapped_column(String(64), index=True)
    channel: Mapped[str] = mapped_column(String(32), default="in_app")
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(48), default="DEADLINE_ALERT")
    is_simulated: Mapped[bool] = mapped_column(Boolean, default=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExecutionLog(Base):
    __tablename__ = "execution_logs"

    log_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("log")
    )
    run_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64), index=True)
    component: Mapped[str] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(64))
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(24), default="OK")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ReflexionLesson(Base):
    __tablename__ = "reflexion_lessons"

    lesson_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("les")
    )
    prompt_version: Mapped[str] = mapped_column(String(32), index=True)
    trigger_pattern: Mapped[str] = mapped_column(String(120))
    mistake_description: Mapped[str] = mapped_column(Text)
    corrective_rule: Mapped[str] = mapped_column(Text)
    authority_scope: Mapped[str] = mapped_column(String(64))
    source_doc_ids: Mapped[list[str]] = mapped_column(JSON, default=list)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PromptVersion(Base):
    __tablename__ = "prompt_versions"

    version_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: new_id("pv")
    )
    agent_name: Mapped[str] = mapped_column(String(64), index=True)
    version_tag: Mapped[str] = mapped_column(String(32), index=True)
    system_instructions: Mapped[str] = mapped_column(Text)
    active_rules: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    eval_metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
