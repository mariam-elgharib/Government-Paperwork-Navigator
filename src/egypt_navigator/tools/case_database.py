"""Tool 7: User case database CRUD tool with strict per-user PostgreSQL isolation."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select

from egypt_navigator.db.models import BusinessCase, UserProfile
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.tools.base import BaseTool


class CaseDatabaseInput(BaseModel):
    action: str = Field(..., pattern="^(create|get|list|mark_step_completed|update_status)$")
    user_id: str = Field(..., min_length=1)
    case_id: str | None = None
    title: str | None = None
    objective: str | None = None
    legal_form: str = "sole_proprietorship"
    activity_type: str = "general_commercial"
    has_physical_shop: bool = True
    estimated_annual_turnover_egp: float = 400000.0
    has_foreign_founders: bool = False
    uses_agent_poa: bool = False
    has_employees: bool = False
    governorate: str = "Cairo"
    step_id: str | None = None
    new_status: str | None = None


class UserCaseDatabaseTool(BaseTool[CaseDatabaseInput]):
    name = "user_case_database"
    description = (
        "Creates, reads, lists, and updates user business establishment cases in PostgreSQL "
        "with strict per-user isolation."
    )
    input_model = CaseDatabaseInput

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    @staticmethod
    def _serialize(c: BusinessCase) -> dict[str, Any]:
        return {
            "case_id": c.case_id,
            "user_id": c.user_id,
            "title": c.title,
            "objective": c.objective,
            "legal_form": c.legal_form,
            "activity_type": c.activity_type,
            "has_physical_shop": c.has_physical_shop,
            "estimated_annual_turnover_egp": c.estimated_annual_turnover_egp,
            "has_foreign_founders": c.has_foreign_founders,
            "uses_agent_poa": c.uses_agent_poa,
            "has_employees": c.has_employees,
            "governorate": c.governorate,
            "status": c.status,
            "completed_steps": c.completed_steps or [],
            "pending_steps": c.pending_steps or [],
            "roadmap": c.roadmap_json or {},
            "checklist": c.checklist_json or {},
            "active_prompt_version": c.active_prompt_version,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }

    def _run(self, params: CaseDatabaseInput) -> dict[str, Any]:
        with self.db.session() as session:
            if params.action == "create":
                if not params.title or not params.objective:
                    raise ValueError("title and objective are required for action='create'")
                user = session.get(UserProfile, params.user_id)
                if user is None:
                    session.add(UserProfile(user_id=params.user_id))
                    session.flush()
                case = BusinessCase(
                    user_id=params.user_id,
                    title=params.title,
                    objective=params.objective,
                    legal_form=params.legal_form,
                    activity_type=params.activity_type,
                    has_physical_shop=params.has_physical_shop,
                    estimated_annual_turnover_egp=params.estimated_annual_turnover_egp,
                    has_foreign_founders=params.has_foreign_founders,
                    uses_agent_poa=params.uses_agent_poa,
                    has_employees=params.has_employees,
                    governorate=params.governorate,
                )
                session.add(case)
                session.flush()
                return {"action": "create", "case": self._serialize(case)}

            if params.action == "list":
                rows = list(
                    session.execute(
                        select(BusinessCase)
                        .where(BusinessCase.user_id == params.user_id)
                        .order_by(BusinessCase.created_at.desc())
                    ).scalars()
                )
                return {
                    "action": "list",
                    "count": len(rows),
                    "cases": [self._serialize(r) for r in rows],
                }

            if not params.case_id:
                raise ValueError(f"case_id is required for action='{params.action}'")

            # Strict user isolation check
            case = session.execute(
                select(BusinessCase).where(
                    BusinessCase.case_id == params.case_id,
                    BusinessCase.user_id == params.user_id,
                )
            ).scalar_one_or_none()
            if case is None:
                raise ValueError(
                    f"Case '{params.case_id}' not found for user '{params.user_id}'."
                )

            if params.action == "get":
                return {"action": "get", "case": self._serialize(case)}

            if params.action == "mark_step_completed":
                if not params.step_id:
                    raise ValueError("step_id is required for mark_step_completed")
                done = list(case.completed_steps or [])
                if params.step_id not in done:
                    done.append(params.step_id)
                case.completed_steps = done
                case.pending_steps = [s for s in (case.pending_steps or []) if s != params.step_id]
                session.flush()
                return {"action": "mark_step_completed", "case": self._serialize(case)}

            if params.action == "update_status":
                if not params.new_status:
                    raise ValueError("new_status is required for update_status")
                case.status = params.new_status
                session.flush()
                return {"action": "update_status", "case": self._serialize(case)}

            raise ValueError(f"Unsupported action: {params.action}")
