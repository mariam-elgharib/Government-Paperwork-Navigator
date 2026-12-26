"""Unit & integration tests for the Traffic Simulator covering all 12 scenario/fault categories."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

from egypt_navigator.api.main import create_app
from egypt_navigator.config import get_settings
from egypt_navigator.db.session import DatabaseManager

ROOT = Path(__file__).resolve().parents[1]


def _load_sim_module():
    spec = importlib.util.spec_from_file_location(
        "traffic_simulator", ROOT / "scripts" / "traffic_simulator.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_session_plan_generates_at_least_300_distinct_users_and_all_12_categories() -> None:
    sim = _load_sim_module()
    plan = sim.build_session_plan(total_sessions=320, seed=42)
    assert len(plan) == 320
    assert len({p["user_id"] for p in plan}) == 320

    expected_categories = {
        "normal_registration",
        "missing_and_expired_docs",
        "arabic_and_english_docs",
        "malformed_pdf",
        "tool_timeout",
        "db_error",
        "retrieval_failure",
        "poisoned_document",
        "prompt_injection",
        "portal_rejection",
        "interrupted_workflow",
        "human_approval_and_rejection",
    }
    assert set(p["category"] for p in plan) == expected_categories


def test_fault_injection_headers_and_malformed_arabic_synthetic_docs(pg_db: DatabaseManager) -> None:
    app = create_app(db=pg_db)
    client = TestClient(app)
    sdir = get_settings().synthetic_dir

    # 1. Tool timeout fault injection -> HTTP 504 + TOOL_TIMEOUT metric
    r_to = client.post(
        "/runs",
        headers={"X-Sim-Fault": "tool_timeout"},
        json={"user_id": "sim_t1", "objective": "Open a shop in Cairo."},
    )
    assert r_to.status_code == 504

    # 2. DB error fault injection -> HTTP 503
    r_db = client.post(
        "/runs",
        headers={"X-Sim-Fault": "db_error"},
        json={"user_id": "sim_t2", "objective": "Open a shop in Cairo."},
    )
    assert r_db.status_code == 503

    # 3. Malformed corrupt PDF -> handled gracefully with extraction error recorded
    r_bad_pdf = client.post(
        "/runs",
        json={
            "user_id": "sim_t3",
            "objective": "Verify my lease in Cairo.",
            "uploaded_files": [
                {"doc_type": "lease_agreement", "file_path": str(sdir / "synthetic_malformed_corrupt.pdf")}
            ],
        },
    )
    assert r_bad_pdf.status_code == 200
    assert len(r_bad_pdf.json()["verification_report"]["extraction_errors"]) == 1

    # 4. Arabic text lease + PNG scan -> processed cleanly
    r_ar = client.post(
        "/runs",
        json={
            "user_id": "sim_t4",
            "objective": "أريد تأسيس منشأة فردية أونلاين من البيت في القاهرة بإيرادات 350,000 EGP",
            "uploaded_files": [
                {"doc_type": "lease_agreement", "file_path": str(sdir / "synthetic_arabic_lease_valid.txt")},
                {"doc_type": "national_id", "file_path": str(sdir / "synthetic_national_id_scan.png")},
            ],
        },
    )
    assert r_ar.status_code == 200
    assert r_ar.json()["verification_report"]["documents_processed"] == 2
