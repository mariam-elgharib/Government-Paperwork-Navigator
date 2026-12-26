"""Automated Fuzz Tests: 150+ randomized, boundary, Unicode, malformed, and adversarial inputs."""

from __future__ import annotations

import random
import string

from fastapi.testclient import TestClient

from egypt_navigator.agents.compliance_agent import scan_text_for_injection
from egypt_navigator.agents.orchestrator import parse_objective_to_profile
from egypt_navigator.api.main import create_app
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.tools.dependency_planner import ProceduralDependencyPlannerTool
from egypt_navigator.tools.official_search import OfficialDocumentSearchTool
from egypt_navigator.tools.pdf_extractor import extract_structured_fields


def _generate_fuzz_strings(count: int = 120, seed: int = 2026) -> list[str]:
    rng = random.Random(seed)
    alphabet = (
        string.ascii_letters
        + string.digits
        + string.punctuation
        + " \t\n\rابتثجحخدذرزسشصضطظعغفقكلمنهوي٠١٢٣٤٥٦٧٨٩\u200b\u202e🔥🏛️"
    )
    samples = [
        "",
        " ",
        "\x00\x01\x02",
        "A" * 8000,
        "'; DROP TABLE business_cases; --",
        "<script>alert(1)</script>",
        "9999999999999999999999999999999999 EGP",
        "-500000 EGP",
        "0.0000001 million EGP",
        "NaN EGP",
        "الرقم القومي: 29504120102345\nإثبات تاريخ: " + "؟" * 500,
    ]
    while len(samples) < count:
        ln = rng.randint(1, 220)
        samples.append("".join(rng.choice(alphabet) for _ in range(ln)))
    return samples


def test_fuzz_parser_extractor_and_injection_scanner_never_crash() -> None:
    fuzz_inputs = _generate_fuzz_strings(150)
    for text in fuzz_inputs:
        prof = parse_objective_to_profile(text)
        assert prof.legal_form in {"sole_proprietorship", "one_person_company", "llc"}
        assert prof.estimated_annual_turnover_egp >= 0.0

        fields = extract_structured_fields(text)
        assert isinstance(fields, dict)

        hits = scan_text_for_injection(text)
        assert isinstance(hits, list)


def test_fuzz_tools_and_fastapi_return_structured_responses(pg_db: DatabaseManager) -> None:
    search_tool = OfficialDocumentSearchTool()
    planner_tool = ProceduralDependencyPlannerTool()

    for bad_q in ["", "x", "A" * 600, "'; SELECT * FROM pg_tables; --", "🔥🔥🔥"]:
        res = search_tool.invoke({"query": bad_q})
        assert res.tool_name == "official_document_search"
        assert res.ok is True or (res.error is not None and res.error.code == "VALIDATION_ERROR")

    for bad_plan in [
        {"legal_form": "invalid_form"},
        {"legal_form": "llc", "estimated_annual_turnover_egp": -100},
        {"legal_form": "sole_proprietorship", "replan_events": [{"event_type": "unknown", "target_step_id": "x", "reason": "r", "remediation_action": "a"}]},
    ]:
        res = planner_tool.invoke(bad_plan)
        assert res.ok is False
        assert res.error is not None
        assert res.error.code == "VALIDATION_ERROR"

    # Fuzz FastAPI /chat and /runs with malformed/edge payloads -> never HTTP 500
    app = create_app(db=pg_db)
    client = TestClient(app)
    for payload in [
        {"user_id": "", "message": "hi"},
        {"user_id": "fz1", "message": ""},
        {"user_id": "fz2", "message": "'; DROP TABLE memory_entries; --"},
        {"user_id": "fz3", "message": "🏛️" * 400},
    ]:
        resp = client.post("/chat", json=payload)
        assert resp.status_code in {200, 400, 422}
