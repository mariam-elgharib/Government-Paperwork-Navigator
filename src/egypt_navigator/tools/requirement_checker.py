"""Tool 4: Document requirement completeness and cross-document consistency checker."""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from egypt_navigator.tools.base import BaseTool

AUTHENTICITY_DISCLAIMER = (
    "DISCLAIMER: Automated completeness and consistency checking ONLY. Visual or "
    "textual inspection CANNOT verify legal authenticity, official stamps, or "
    "government validity. Original documents must be inspected by the competent Egyptian authority."
)

REQUIRED_FIELDS_BY_DOC_TYPE: dict[str, list[str]] = {
    "national_id": ["full_name", "national_id", "expiry_date"],
    "passport": ["full_name", "passport_number", "nationality", "expiry_date"],
    "lease_agreement": ["full_name", "address", "issue_date", "has_proof_of_date"],
    "utility_bill": ["address", "issue_date", "meter_or_account_number"],
    "power_of_attorney": ["full_name", "issue_date", "poa_authorizes_formation"],
    "trade_name_certificate": ["trade_name", "issue_date"],
    "bank_deposit_certificate": ["trade_name", "bank_deposit_egp", "issue_date"],
    "auditor_certificate": ["full_name", "issue_date"],
    "legal_counsel_bar_card": ["full_name", "expiry_date"],
    "tax_card": ["full_name", "tax_registration_number", "address"],
    "chamber_certificate": ["full_name", "address", "issue_date"],
}


class SubmittedDocumentPayload(BaseModel):
    doc_type: str
    filename: str
    extracted_fields: dict[str, Any] = Field(default_factory=dict)
    is_synthetic: bool = False


class RequirementCheckerInput(BaseModel):
    legal_form: str = Field(..., pattern="^(sole_proprietorship|one_person_company|llc)$")
    has_physical_shop: bool = True
    has_foreign_founders: bool = False
    uses_agent_poa: bool = False
    agent_is_also_partner: bool = False
    activity_type: str = "general_commercial"
    documents: list[SubmittedDocumentPayload] = Field(default_factory=list)


def get_required_doc_types(params: RequirementCheckerInput) -> list[str]:
    req = ["passport" if params.has_foreign_founders else "national_id"]
    if params.has_physical_shop or params.legal_form == "sole_proprietorship":
        req.extend(["lease_agreement", "utility_bill"])
    if params.legal_form in {"llc", "one_person_company"}:
        req.extend(["trade_name_certificate", "auditor_certificate", "legal_counsel_bar_card"])
    if params.legal_form == "one_person_company":
        req.append("bank_deposit_certificate")
    if params.uses_agent_poa:
        req.append("power_of_attorney")
    return req


class DocumentRequirementCheckerTool(BaseTool[RequirementCheckerInput]):
    name = "document_requirement_checker"
    description = (
        "Validates uploaded documents against verified Egyptian legal-form requirements, "
        "flags missing documents, missing fields, expired IDs, missing Real Estate Publicity "
        "Proof of Date stamps, and cross-document name/address inconsistencies."
    )
    input_model = RequirementCheckerInput

    def _run(self, params: RequirementCheckerInput) -> dict[str, Any]:
        required_types = get_required_doc_types(params)
        docs_by_type: dict[str, list[SubmittedDocumentPayload]] = {}
        for doc in params.documents:
            docs_by_type.setdefault(doc.doc_type, []).append(doc)

        missing_documents = [dt for dt in required_types if dt not in docs_by_type]
        per_document_issues: list[dict[str, Any]] = []
        inconsistencies: list[str] = []
        today = date(2026, 12, 18)

        # Field-level checks per uploaded document
        for doc in params.documents:
            fields = doc.extracted_fields
            expected = REQUIRED_FIELDS_BY_DOC_TYPE.get(doc.doc_type, [])
            missing_fields: list[str] = []
            warnings: list[str] = []

            for f in expected:
                val = fields.get(f)
                if val is None or val == "":
                    missing_fields.append(f)
                elif f == "has_proof_of_date" and val is False:
                    missing_fields.append("proof_of_date_stamp_from_real_estate_publicity")
                    warnings.append(
                        "Lease agreement lacks 'Proof of Date' (إثبات تاريخ) stamp from "
                        "Real Estate Publicity (الشهر العقاري) — ETA and ITDA will reject it."
                    )
                elif f == "poa_authorizes_formation" and val is False:
                    missing_fields.append("explicit_company_formation_clause")
                    warnings.append(
                        "Power of Attorney does not explicitly authorize establishing companies/entities."
                    )

            # LLC partner-agent self-contracting clause rule (GAFI)
            if (
                doc.doc_type == "power_of_attorney"
                and params.legal_form == "llc"
                and params.agent_is_also_partner
                and not fields.get("poa_has_self_contracting", False)
            ):
                missing_fields.append("poa_self_contracting_clause")
                warnings.append(
                    "GAFI LLC rule: When the agent is also a partner, the PoA MUST include "
                    "'contracting with oneself and others' (التعاقد مع النفس والغير)."
                )

            # Expiry check
            exp_str = fields.get("expiry_date")
            if isinstance(exp_str, str):
                try:
                    exp_date = date.fromisoformat(exp_str)
                    if exp_date < today:
                        warnings.append(
                            f"Document '{doc.filename}' appears EXPIRED as of {exp_str}."
                        )
                except ValueError:
                    pass

            # Utility bill recency check (<= 90 days recommended)
            if doc.doc_type == "utility_bill" and isinstance(fields.get("issue_date"), str):
                try:
                    bill_date = date.fromisoformat(fields["issue_date"])
                    age_days = (today - bill_date).days
                    if age_days > 90:
                        warnings.append(
                            f"Utility bill dated {bill_date.isoformat()} is {age_days} days old; "
                            "ETA/ITDA require a recent utility bill (typically within 3 months)."
                        )
                except ValueError:
                    pass

            per_document_issues.append(
                {
                    "filename": doc.filename,
                    "doc_type": doc.doc_type,
                    "is_synthetic": doc.is_synthetic,
                    "missing_fields": missing_fields,
                    "warnings": warnings,
                    "complete": len(missing_fields) == 0 and len(warnings) == 0,
                }
            )

        # Cross-document consistency checks (Name & Address)
        id_docs = docs_by_type.get("national_id", []) + docs_by_type.get("passport", [])
        lease_docs = docs_by_type.get("lease_agreement", [])
        utility_docs = docs_by_type.get("utility_bill", [])

        if id_docs and lease_docs:
            id_name = str(id_docs[0].extracted_fields.get("full_name", "")).strip()
            lease_name = str(lease_docs[0].extracted_fields.get("full_name", "")).strip()
            if id_name and lease_name and fuzz.token_sort_ratio(id_name, lease_name) < 80:
                inconsistencies.append(
                    f"Owner name mismatch: Identity doc says '{id_name}', "
                    f"but Lease Agreement says '{lease_name}'."
                )

        if lease_docs and utility_docs:
            lease_addr = str(lease_docs[0].extracted_fields.get("address", "")).strip()
            bill_addr = str(utility_docs[0].extracted_fields.get("address", "")).strip()
            if lease_addr and bill_addr and fuzz.token_sort_ratio(lease_addr, bill_addr) < 72:
                inconsistencies.append(
                    f"Premises address mismatch: Lease says '{lease_addr}', "
                    f"but Utility Bill says '{bill_addr}'. ETA/ITDA require matching premises address."
                )

        has_doc_errors = any(not item["complete"] for item in per_document_issues)
        overall_ready = not missing_documents and not has_doc_errors and not inconsistencies

        return {
            "legal_form": params.legal_form,
            "required_document_types": required_types,
            "missing_documents": missing_documents,
            "per_document_checks": per_document_issues,
            "cross_document_inconsistencies": inconsistencies,
            "overall_completeness_passed": overall_ready,
            "authenticity_verified": False,
            "authenticity_disclaimer": AUTHENTICITY_DISCLAIMER,
        }
