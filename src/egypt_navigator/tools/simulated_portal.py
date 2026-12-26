"""Tool 8: Clearly-labeled Simulated Egyptian Government Application Portal."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field

from egypt_navigator.db.models import SimulatedApplication
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.tools.base import BaseTool

SIMULATION_BANNER = (
    "[SIMULATED GOVERNMENT PORTAL - NOT AN OFFICIAL SUBMISSION] "
    "No authorized live API exists for this Egyptian authority. This operation "
    "simulates portal validation and tracking locally for workflow testing."
)

PORTAL_NAMES: dict[str, str] = {
    "GAFI": "Simulated GAFI e-Incorporation Portal (mirror of gafi.gov.eg)",
    "ITDA": "Simulated ITDA Commercial Registry Portal (mirror of itda.gov.eg)",
    "ETA": "Simulated ETA e-Services Tax Portal (mirror of eservice.incometax.gov.eg)",
    "MSMEDA": "Simulated MSMEDA One-Stop-Shop Portal (mirror of msmeda.org.eg)",
    "LOCAL_LICENSING_CENTER": "Simulated Public Shops Licensing Center (Law 154/2019)",
    "NOSI": "Simulated NOSI Employer Portal (mirror of nosi.gov.eg)",
}


class SimulatedPortalInput(BaseModel):
    user_id: str = Field(..., min_length=1)
    case_id: str = Field(..., min_length=1)
    authority: str = Field(
        ...,
        pattern="^(GAFI|ITDA|ETA|MSMEDA|LOCAL_LICENSING_CENTER|NOSI)$",
    )
    procedure_code: str = Field(..., min_length=2)
    human_approved: bool = Field(
        default=False,
        description="Must be True to execute a simulated submission after human approval.",
    )
    submitted_documents: list[str] = Field(default_factory=list)
    document_metadata: dict[str, Any] = Field(default_factory=dict)
    force_simulation_outcome: str | None = Field(
        default=None,
        pattern="^(APPROVED|UNDER_REVIEW|MISSING_DOCUMENTS|REJECTED)$",
    )


class SimulatedGovernmentPortalTool(BaseTool[SimulatedPortalInput]):
    name = "simulated_government_portal"
    description = (
        "Submits an application to a clearly labeled SIMULATED Egyptian government portal "
        "(GAFI, ITDA, ETA, MSMEDA, Local Licensing Center, NOSI). Enforces human approval, "
        "validates authority prerequisites, and returns realistic simulated outcomes & tracking."
    )
    input_model = SimulatedPortalInput

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def _evaluate_authority_rules(
        self, params: SimulatedPortalInput
    ) -> tuple[str, str, str | None, str | None]:
        """Return (status, feedback, next_deadline, renewal_date)."""
        today = date(2026, 12, 18)
        docs = set(params.submitted_documents)
        meta = params.document_metadata

        if params.force_simulation_outcome:
            outcome = params.force_simulation_outcome
            fb = {
                "APPROVED": "Simulated authority review passed all checks.",
                "UNDER_REVIEW": "Simulated application queued for authority officer review.",
                "MISSING_DOCUMENTS": "Simulated review paused: required supporting document missing.",
                "REJECTED": "Simulated rejection: submitted paperwork failed compliance verification.",
            }[outcome]
            return (
                outcome,
                fb,
                (today + timedelta(days=14)).isoformat(),
                (today + timedelta(days=365 * 5)).isoformat() if outcome == "APPROVED" else None,
            )

        if params.authority == "ETA":
            if "lease_agreement" in docs and meta.get("has_proof_of_date") is False:
                return (
                    "REJECTED",
                    "REJECTED BY SIMULATED ETA: Lease agreement lacks Real Estate Publicity 'Proof of Date' (إثبات تاريخ).",
                    (today + timedelta(days=15)).isoformat(),
                    None,
                )
            if "national_id" not in docs and "passport" not in docs:
                return (
                    "MISSING_DOCUMENTS",
                    "SIMULATED ETA: Valid National ID or Passport copy is missing.",
                    (today + timedelta(days=10)).isoformat(),
                    None,
                )
            if "utility_bill" not in docs:
                return (
                    "MISSING_DOCUMENTS",
                    "SIMULATED ETA: Recent electricity utility bill is missing.",
                    (today + timedelta(days=10)).isoformat(),
                    None,
                )
            return (
                "APPROVED",
                "SIMULATED ETA: Tax file opened and site inspection scheduled within 24-48h. Tax Card valid 5 years.",
                (today + timedelta(days=2)).isoformat(),
                (today + timedelta(days=365 * 5)).isoformat(),
            )

        if params.authority == "GAFI":
            if meta.get("legal_form") in {"llc", "one_person_company"} and "trade_name_certificate" not in docs:
                return (
                    "REJECTED",
                    "REJECTED BY SIMULATED GAFI: Trade Name Non-Confusion Certificate (شهادة عدم الالتباس) is mandatory before incorporation.",
                    (today + timedelta(days=10)).isoformat(),
                    None,
                )
            if meta.get("legal_form") == "one_person_company" and "bank_deposit_certificate" not in docs:
                return (
                    "MISSING_DOCUMENTS",
                    "SIMULATED GAFI: Bank Capital Deposit Certificate is required for One-Person Company.",
                    (today + timedelta(days=10)).isoformat(),
                    None,
                )
            if meta.get("agent_is_also_partner") and not meta.get("poa_has_self_contracting", True):
                return (
                    "REJECTED",
                    "REJECTED BY SIMULATED GAFI: Partner-agent PoA lacks required 'contracting with oneself and others' clause.",
                    (today + timedelta(days=10)).isoformat(),
                    None,
                )
            return (
                "APPROVED",
                "SIMULATED GAFI: Incorporation approved; simulated Commercial Register & Tax Card linked.",
                (today + timedelta(days=5)).isoformat(),
                (today + timedelta(days=365 * 5)).isoformat(),
            )

        if params.authority == "ITDA":
            if "tax_card" not in docs and not meta.get("tax_card_issued", False):
                return (
                    "REJECTED",
                    "REJECTED BY SIMULATED ITDA: Certified Tax Card (or tax file proof) is required prior to Commercial Register issuance.",
                    (today + timedelta(days=14)).isoformat(),
                    None,
                )
            if "chamber_certificate" not in docs and not meta.get("chamber_issued", False):
                return (
                    "MISSING_DOCUMENTS",
                    "SIMULATED ITDA: Original Chamber of Commerce Certificate of Practice is missing.",
                    (today + timedelta(days=14)).isoformat(),
                    None,
                )
            return (
                "APPROVED",
                "SIMULATED ITDA: Commercial Register issued under Law 34/1976 (5-year validity).",
                None,
                (today + timedelta(days=365 * 5)).isoformat(),
            )

        return (
            "UNDER_REVIEW",
            f"SIMULATED {params.authority}: Application received and queued for inspection.",
            (today + timedelta(days=14)).isoformat(),
            (today + timedelta(days=365)).isoformat(),
        )

    def _run(self, params: SimulatedPortalInput) -> dict[str, Any]:
        if not params.human_approved:
            raise ValueError(
                "Human approval is REQUIRED before submitting even a simulated government application."
            )

        status, feedback, next_deadline, renewal_date = self._evaluate_authority_rules(params)
        tracking = f"SIM-{params.authority[:4]}-{uuid4().hex[:8].upper()}"
        portal_name = PORTAL_NAMES[params.authority]

        with self.db.session() as session:
            record = SimulatedApplication(
                user_id=params.user_id,
                case_id=params.case_id,
                authority=params.authority,
                portal_name=portal_name,
                procedure_code=params.procedure_code,
                is_simulated=True,
                status=status,
                submitted_payload={
                    "submitted_documents": params.submitted_documents,
                    "document_metadata": params.document_metadata,
                },
                authority_feedback=feedback,
                tracking_number=tracking,
                next_deadline=next_deadline,
                renewal_date=renewal_date,
            )
            session.add(record)
            session.flush()
            app_id = record.app_id

        return {
            "is_simulated": True,
            "simulation_banner": SIMULATION_BANNER,
            "app_id": app_id,
            "tracking_number": tracking,
            "authority": params.authority,
            "portal_name": portal_name,
            "procedure_code": params.procedure_code,
            "status": status,
            "authority_feedback": feedback,
            "next_deadline": next_deadline,
            "renewal_date": renewal_date,
        }
