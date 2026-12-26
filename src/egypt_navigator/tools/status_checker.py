"""Tool 9: Application status, deadlines, and renewal checker."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select

from egypt_navigator.db.models import SimulatedApplication
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.tools.base import BaseTool


class StatusCheckerInput(BaseModel):
    user_id: str = Field(..., min_length=1)
    case_id: str | None = None
    tracking_number: str | None = None


class ApplicationStatusCheckerTool(BaseTool[StatusCheckerInput]):
    name = "application_status_checker"
    description = (
        "Checks status, authority feedback, pending deadlines, and renewal dates "
        "for simulated government applications belonging to the requesting user."
    )
    input_model = StatusCheckerInput

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def _run(self, params: StatusCheckerInput) -> dict[str, Any]:
        with self.db.session() as session:
            stmt = select(SimulatedApplication).where(
                SimulatedApplication.user_id == params.user_id
            )
            if params.case_id:
                stmt = stmt.where(SimulatedApplication.case_id == params.case_id)
            if params.tracking_number:
                stmt = stmt.where(
                    SimulatedApplication.tracking_number == params.tracking_number
                )
            stmt = stmt.order_by(SimulatedApplication.created_at.desc())
            rows = list(session.execute(stmt).scalars())

        apps: list[dict[str, Any]] = []
        action_required: list[dict[str, Any]] = []
        upcoming_renewals: list[dict[str, Any]] = []

        for r in rows:
            item = {
                "app_id": r.app_id,
                "case_id": r.case_id,
                "authority": r.authority,
                "portal_name": r.portal_name,
                "procedure_code": r.procedure_code,
                "tracking_number": r.tracking_number,
                "is_simulated": True,
                "status": r.status,
                "authority_feedback": r.authority_feedback,
                "next_deadline": r.next_deadline,
                "renewal_date": r.renewal_date,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            apps.append(item)
            if r.status in {"REJECTED", "MISSING_DOCUMENTS"}:
                action_required.append(
                    {
                        "tracking_number": r.tracking_number,
                        "authority": r.authority,
                        "status": r.status,
                        "feedback": r.authority_feedback,
                        "deadline": r.next_deadline,
                    }
                )
            if r.renewal_date:
                upcoming_renewals.append(
                    {
                        "authority": r.authority,
                        "procedure_code": r.procedure_code,
                        "renewal_date": r.renewal_date,
                    }
                )

        return {
            "is_simulated": True,
            "application_count": len(apps),
            "applications": apps,
            "action_required": action_required,
            "upcoming_renewals": upcoming_renewals,
        }
