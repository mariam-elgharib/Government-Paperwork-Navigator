"""Tool 10: Simulated notification dispatcher recorded in PostgreSQL."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from egypt_navigator.db.models import NotificationRecord
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.tools.base import BaseTool


class NotificationInput(BaseModel):
    user_id: str = Field(..., min_length=1)
    case_id: str = Field(..., min_length=1)
    channel: str = Field(default="in_app", pattern="^(in_app|email_sim|sms_sim)$")
    title: str = Field(..., min_length=3, max_length=200)
    body: str = Field(..., min_length=5, max_length=2000)
    category: str = Field(
        default="DEADLINE_ALERT",
        pattern="^(DEADLINE_ALERT|APPROVAL_REQUIRED|REJECTION_ALERT|RENEWAL_REMINDER|STATUS_UPDATE)$",
    )


class NotificationSimulatorTool(BaseTool[NotificationInput]):
    name = "notification_simulator"
    description = (
        "Dispatches clearly labeled simulated notifications (in-app, simulated email, "
        "or simulated SMS) for deadlines, renewals, rejections, and human approvals."
    )
    input_model = NotificationInput

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def _run(self, params: NotificationInput) -> dict[str, Any]:
        with self.db.session() as session:
            notif = NotificationRecord(
                user_id=params.user_id,
                case_id=params.case_id,
                channel=params.channel,
                title=f"[SIMULATED] {params.title}",
                body=params.body,
                category=params.category,
                is_simulated=True,
            )
            session.add(notif)
            session.flush()
            notif_id = notif.notification_id
            sent_at = notif.sent_at.isoformat() if notif.sent_at else ""

        return {
            "is_simulated": True,
            "notification_id": notif_id,
            "channel": params.channel,
            "title": f"[SIMULATED] {params.title}",
            "category": params.category,
            "sent_at": sent_at,
        }
