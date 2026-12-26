"""Tests for all 10 typed, validated tools, timeouts, retries, and structured errors."""

from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel

from egypt_navigator.config import get_settings
from egypt_navigator.tools.base import BaseTool, TransientToolException
from egypt_navigator.tools.registry import ToolRegistry


class _DummyInput(BaseModel):
    mode: str


class _FlakyTimeoutTool(BaseTool[_DummyInput]):
    name = "flaky_test_tool"
    description = "Tests retries and timeouts"
    input_model = _DummyInput

    def __init__(self) -> None:
        self.calls = 0

    def _run(self, params: _DummyInput) -> dict[str, Any]:
        self.calls += 1
        if params.mode == "sleep":
            time.sleep(0.5)
            return {"slept": True}
        if params.mode == "flaky" and self.calls < 2:
            raise TransientToolException("Temporary network blip")
        return {"calls": self.calls}


def test_all_ten_tools_registered_with_schemas(tools: ToolRegistry) -> None:
    names = tools.list_tools()
    assert len(names) == 10
    expected = {
        "official_document_search",
        "pdf_document_extractor",
        "ocr_document_reader",
        "document_requirement_checker",
        "application_checklist_generator",
        "procedural_dependency_planner",
        "user_case_database",
        "simulated_government_portal",
        "application_status_checker",
        "notification_simulator",
    }
    assert set(names) == expected
    assert len(tools.export_schemas()) == 10


def test_validation_error_and_unknown_tool_structured_errors(tools: ToolRegistry) -> None:
    bad = tools.call("official_document_search", {"query": "a", "top_k": 999})
    assert bad.ok is False
    assert bad.error is not None
    assert bad.error.code == "VALIDATION_ERROR"

    unknown = tools.call("nonexistent_tool", {})
    assert unknown.ok is False
    assert unknown.error is not None
    assert unknown.error.code == "UNKNOWN_TOOL"


def test_tool_timeout_and_retry_mechanics() -> None:
    flaky = _FlakyTimeoutTool()
    res_retry = flaky.invoke({"mode": "flaky"}, max_retries=2)
    assert res_retry.ok is True
    assert res_retry.retries_used == 1

    res_timeout = flaky.invoke({"mode": "sleep"}, timeout_seconds=0.1, max_retries=0)
    assert res_timeout.ok is False
    assert res_timeout.error is not None
    assert res_timeout.error.code == "TOOL_TIMEOUT"


def test_pdf_ocr_and_requirement_checker_tools(tools: ToolRegistry) -> None:
    sdir = get_settings().synthetic_dir

    pdf_res = tools.call(
        "pdf_document_extractor",
        {"file_path": str(sdir / "synthetic_lease_valid_stamped.pdf")},
    )
    assert pdf_res.ok is True
    assert pdf_res.data["is_synthetic"] is True
    assert pdf_res.data["extracted_fields"]["has_proof_of_date"] is True

    ocr_res = tools.call(
        "ocr_document_reader",
        {"file_path": str(sdir / "synthetic_national_id_scan.png")},
    )
    assert ocr_res.ok is True
    assert ocr_res.data["legibility_check_passed"] is True
    assert ocr_res.data["extracted_fields"]["national_id"] == "29504120102345"

    # Cross-document address mismatch check
    bad_bill = tools.call(
        "pdf_document_extractor",
        {"file_path": str(sdir / "synthetic_utility_bill_address_mismatch.pdf")},
    )
    chk = tools.call(
        "document_requirement_checker",
        {
            "legal_form": "sole_proprietorship",
            "has_physical_shop": True,
            "documents": [
                {
                    "doc_type": "national_id",
                    "filename": "synthetic_national_id_scan.png",
                    "extracted_fields": ocr_res.data["extracted_fields"],
                    "is_synthetic": True,
                },
                {
                    "doc_type": "lease_agreement",
                    "filename": "synthetic_lease_valid_stamped.pdf",
                    "extracted_fields": pdf_res.data["extracted_fields"],
                    "is_synthetic": True,
                },
                {
                    "doc_type": "utility_bill",
                    "filename": "synthetic_utility_bill_address_mismatch.pdf",
                    "extracted_fields": bad_bill.data["extracted_fields"],
                    "is_synthetic": True,
                },
            ],
        },
    )
    assert chk.ok is True
    assert chk.data["authenticity_verified"] is False
    assert chk.data["overall_completeness_passed"] is False
    assert any("address mismatch" in i.lower() for i in chk.data["cross_document_inconsistencies"])


def test_simulated_portal_enforces_human_approval_and_labels_simulation(tools: ToolRegistry) -> None:
    blocked = tools.call(
        "simulated_government_portal",
        {
            "user_id": "u1",
            "case_id": "c1",
            "authority": "ETA",
            "procedure_code": "tax_card",
            "human_approved": False,
        },
    )
    assert blocked.ok is False
    assert blocked.error is not None
    assert "human approval" in blocked.error.message.lower()

    approved = tools.call(
        "simulated_government_portal",
        {
            "user_id": "u1",
            "case_id": "c1",
            "authority": "ETA",
            "procedure_code": "tax_card",
            "human_approved": True,
            "submitted_documents": ["national_id", "lease_agreement", "utility_bill"],
            "document_metadata": {"has_proof_of_date": True},
        },
    )
    assert approved.ok is True
    assert approved.data["is_simulated"] is True
    assert "SIMULATED" in approved.data["simulation_banner"]
    assert approved.data["status"] == "APPROVED"

    status = tools.call("application_status_checker", {"user_id": "u1", "case_id": "c1"})
    assert status.ok is True
    assert status.data["application_count"] == 1

    notif = tools.call(
        "notification_simulator",
        {
            "user_id": "u1",
            "case_id": "c1",
            "channel": "email_sim",
            "title": "Tax Card Renewal",
            "body": "Simulated 5-year renewal reminder.",
            "category": "RENEWAL_REMINDER",
        },
    )
    assert notif.ok is True
    assert notif.data["is_simulated"] is True
