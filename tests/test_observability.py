"""Tests for Phase 2 observability: PII redaction, PSI/KS drift detection, OTel, Prometheus, Loki."""

from __future__ import annotations

from egypt_navigator.observability import (
    DriftDetector,
    compute_ks,
    compute_psi,
    estimate_llm_cost_usd,
    get_loki_shipper,
    log_structured,
    redact_pii_text,
    redact_pii_value,
    render_prometheus_metrics,
    sanitize_span_attributes,
    traced_span,
)


def test_pii_redaction_for_telemetry_strings_dicts_and_spans() -> None:
    raw = (
        "Owner Ahmed National ID 29504120102345 phone +201012345678 "
        "email ahmed.hassan@example.eg Passport: A98765432"
    )
    redacted = redact_pii_text(raw)
    assert "29504120102345" not in redacted
    assert "[REDACTED_NID_2345]" in redacted
    assert "+201012345678" not in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "ahmed.hassan@example.eg" not in redacted
    assert "[REDACTED_EMAIL]" in redacted
    assert "A98765432" not in redacted

    nested = redact_pii_value(
        {
            "national_id": "29504120102345",
            "full_name": "Ahmed Mahmoud",
            "safe_note": "Call 01122334455 for inspection",
            "api_key": "sk-secret-123",
        }
    )
    assert nested["national_id"] == "[REDACTED_PII]"
    assert nested["full_name"] == "[REDACTED_PII]"
    assert nested["api_key"] == "[REDACTED_PII]"
    assert "01122334455" not in nested["safe_note"]

    span_attrs = sanitize_span_attributes(
        {"user.email": "user@test.eg", "full_name": "Secret Name", "step_count": 4}
    )
    assert "user@test.eg" not in str(span_attrs["user.email"])
    assert span_attrs["full_name"] == "[REDACTED_PII]"
    assert span_attrs["step_count"] == 4


def test_psi_and_ks_drift_detector_stable_vs_drifted() -> None:
    detector = DriftDetector(psi_threshold=0.25, ks_alpha=0.01, min_samples=10)

    # Stable observations matching reference turnover distribution (EGP 250k - 1.5M)
    for v in [280_000, 350_000, 420_000, 500_000, 620_000, 750_000, 900_000, 1_100_000, 1_300_000, 450_000, 550_000, 800_000]:
        detector.observe("turnover_egp", v)
    stable_rep = detector.evaluate_feature("turnover_egp")
    assert stable_rep.drift_detected is False
    assert stable_rep.status == "STABLE"

    # Strongly shifted turnover distribution (EGP 18M - 45M) -> MUST trigger PSI & KS drift!
    detector.reset_window("turnover_egp")
    for v in [18_000_000, 22_000_000, 25_000_000, 30_000_000, 32_000_000, 35_000_000, 40_000_000, 45_000_000, 28_000_000, 38_000_000, 42_000_000, 50_000_000]:
        detector.observe("turnover_egp", v)
    drift_rep = detector.evaluate_feature("turnover_egp")
    assert drift_rep.drift_detected is True
    assert drift_rep.status == "DRIFT_DETECTED"
    assert drift_rep.psi >= 0.25
    assert drift_rep.ks_pvalue < 0.01

    assert compute_psi([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], [100, 110, 120, 130, 140, 150, 160, 170, 180, 190]) > 0.25
    ks_stat, ks_p = compute_ks([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], [100, 110, 120, 130, 140, 150, 160, 170, 180, 190])
    assert ks_stat > 0.9 and ks_p < 0.01


def test_otel_span_loki_redaction_and_prometheus_metrics() -> None:
    assert estimate_llm_cost_usd("gemini-2.5-flash", 1000, 500) > 0.0
    assert estimate_llm_cost_usd("rule-engine-v1", 1000, 500) == 0.0

    with traced_span("test.root", {"national_id": "29504120102345", "agent.name": "TestAgent"}):
        entry = log_structured(
            component="TestComponent",
            event="TEST_EVENT",
            message="User 29504120102345 called 01099887766",
            email="test@egypt.eg",
        )
    assert "29504120102345" not in entry["line"]
    assert "01099887766" not in entry["line"]
    assert "test@egypt.eg" not in entry["line"]
    assert len(get_loki_shipper().recent_logs) >= 1

    body, ctype = render_prometheus_metrics()
    text = body.decode("utf-8")
    assert "text/plain" in ctype
    assert "navigator_drift_psi_score" in text
    assert "navigator_tool_calls_total" in text
    assert "navigator_llm_cost_usd_total" in text


def test_fastapi_metrics_and_drift_endpoints_with_instrumented_run(pg_db) -> None:
    from fastapi.testclient import TestClient
    from egypt_navigator.api.main import create_app

    app = create_app(db=pg_db)
    client = TestClient(app)

    run_resp = client.post(
        "/runs",
        json={
            "user_id": "obs_user",
            "objective": "Open a sole proprietorship shop in Cairo with 600,000 EGP turnover.",
        },
    )
    assert run_resp.status_code == 200

    metrics_resp = client.get("/metrics")
    assert metrics_resp.status_code == 200
    body = metrics_resp.text
    assert 'navigator_agent_executions_total{agent="ResearchAgent"' in body
    assert 'navigator_agent_executions_total{agent="PlanningAgent"' in body
    assert 'navigator_tool_calls_total{' in body
    assert 'navigator_llm_calls_total{' in body
    assert 'navigator_http_requests_total{' in body

    drift_resp = client.get("/observability/drift")
    assert drift_resp.status_code == 200
    data = drift_resp.json()
    assert "features" in data
    assert len(data["features"]) == 4
