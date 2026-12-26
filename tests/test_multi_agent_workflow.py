"""End-to-end tests for multi-agent orchestration, dynamic replanning, checkpoint recovery, and API."""

from __future__ import annotations

from fastapi.testclient import TestClient

from egypt_navigator.agents.orchestrator import MainOrchestratorAgent
from egypt_navigator.api.main import create_app
from egypt_navigator.config import get_settings
from egypt_navigator.db.session import DatabaseManager


def test_full_workflow_human_approval_and_dynamic_replan_on_rejection(pg_db: DatabaseManager) -> None:
    orch = MainOrchestratorAgent(db=pg_db)
    sdir = get_settings().synthetic_dir

    # Upload a lease MISSING Proof of Date -> compliance flags it, replan injects remediation,
    # and if user approves simulated ETA submission anyway, simulated ETA REJECTS it and replans!
    paused = orch.run_case(
        user_id="e2e_user",
        objective="Open a sole proprietorship retail shop in Cairo with 750,000 EGP turnover and submit ETA tax file.",
        uploaded_files=[
            {"doc_type": "national_id", "file_path": str(sdir / "synthetic_national_id_valid.pdf")},
            {"doc_type": "lease_agreement", "file_path": str(sdir / "synthetic_lease_missing_proof_of_date.pdf")},
            {"doc_type": "utility_bill", "file_path": str(sdir / "synthetic_utility_bill_valid.pdf")},
        ],
    )
    assert paused["status"] == "AWAITING_APPROVAL"
    assert paused["approval_request_id"] is not None
    assert paused["roadmap"]["replan_applied"] is True
    assert any(s["is_remediation"] for s in paused["roadmap"]["steps"])

    # Approve -> simulated ETA portal evaluates rules -> REJECTED due to missing Proof of Date -> replans again!
    final = orch.decide_approval(
        approval_id=paused["approval_request_id"],
        user_id="e2e_user",
        decision="APPROVED",
        reviewer_note="Submit to simulated ETA to verify rejection handling",
    )
    assert final["status"] == "COMPLETED"
    assert len(final["simulated_submissions"]) == 1
    sim = final["simulated_submissions"][0]
    assert sim["is_simulated"] is True
    assert sim["status"] == "REJECTED"
    assert any("REJECTED" in note for note in final["roadmap"]["replan_notes"])


def test_interrupted_workflow_recovery_from_postgresql_checkpoint(pg_db: DatabaseManager) -> None:
    orch = MainOrchestratorAgent(db=pg_db)
    interrupted = orch.run_case(
        user_id="recover_user",
        objective="Open an online only sole proprietorship e-commerce business in Cairo with 300,000 EGP turnover.",
        simulate_interruption_after="RESEARCH",
    )
    assert interrupted["status"] == "INTERRUPTED"
    assert interrupted["current_stage"] == "RESEARCH"

    recovered = orch.resume_run(run_id=interrupted["run_id"], user_id="recover_user")
    assert recovered["status"] in {"COMPLETED", "AWAITING_APPROVAL"}
    assert recovered["roadmap"]["total_steps"] >= 5


def test_fastapi_endpoints_end_to_end(pg_db: DatabaseManager) -> None:
    app = create_app(db=pg_db)
    client = TestClient(app)

    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["database"]["dialect"] == "postgresql"
    assert h.json()["tools_registered"] == 10

    run_resp = client.post(
        "/runs",
        json={
            "user_id": "api_user",
            "objective": "Start a One-Person Company online only design studio in Giza with 300,000 EGP turnover.",
        },
    )
    assert run_resp.status_code == 200
    payload = run_resp.json()
    run_id = payload["run_id"]

    trace_resp = client.get(f"/runs/{run_id}/trace", params={"user_id": "api_user"})
    assert trace_resp.status_code == 200
    assert len(trace_resp.json()["messages"]) >= 4
    assert len(trace_resp.json()["checkpoints"]) >= 4

    # Cross-user trace access must be blocked (404)
    forbidden = client.get(f"/runs/{run_id}/trace", params={"user_id": "other_user"})
    assert forbidden.status_code == 404
