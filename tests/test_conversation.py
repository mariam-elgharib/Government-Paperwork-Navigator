"""Tests for multi-turn conversational navigation, Q&A, follow-up updates, and step tracking."""

from __future__ import annotations

from egypt_navigator.agents.conversation import ConversationalNavigator
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.db.models import BusinessCase
from egypt_navigator.tools.base import ToolError, ToolResult
from sqlalchemy import select


def test_multi_turn_online_business_conversation_and_step_completion(pg_db: DatabaseManager) -> None:
    nav = ConversationalNavigator(db=pg_db)

    # Turn 1: Casual opener for online business
    t1 = nav.chat(user_id="chat_u1", message="I want to open an online business from home")
    assert t1["mode"] == "workflow"
    assert t1["case_id"] is not None
    assert t1["run_result"]["profile"]["has_physical_shop"] is False
    assert "no Law 154/2019 physical shop license" in t1["reply"]

    case_id = t1["case_id"]

    # Turn 2: Casual follow-up updating city & turnover over VAT threshold
    t2 = nav.chat(
        user_id="chat_u1",
        case_id=case_id,
        message="It's just me in Alexandria and I expect 650k a year with 2 employees",
    )
    assert t2["case_id"] == case_id
    assert t2["run_result"]["profile"]["governorate"] == "Alexandria"
    assert t2["run_result"]["profile"]["estimated_annual_turnover_egp"] == 650_000.0
    assert t2["run_result"]["profile"]["has_employees"] is True
    step_ids = [s["step_id"] for s in t2["run_result"]["roadmap"]["steps"]]
    assert "eta_vat_registration" in step_ids
    assert "nosi_social_insurance" in step_ids
    assert "public_shop_license" not in step_ids

    # Turn 3: Targeted Q&A inside the same conversation
    t3 = nav.chat(
        user_id="chat_u1",
        case_id=case_id,
        message="What is Law 6 of 2025?",
    )
    assert t3["mode"] == "qa"
    assert "20 million" in t3["reply"] or "0.4%" in t3["reply"]

    # Turn 4: Mark step completed via natural language
    t4 = nav.chat(
        user_id="chat_u1",
        case_id=case_id,
        message="I finished the lease proof of date stamp",
    )
    assert t4["mode"] == "step_completed"
    assert "real_estate_proof_of_date" in t4["reply"]
    ready_steps = t4["run_result"]["roadmap"]["ready_steps"]
    assert "eta_tax_card" in ready_steps


def test_advice_only_mode_does_not_create_or_update_a_case(pg_db: DatabaseManager) -> None:
    nav = ConversationalNavigator(db=pg_db)

    blocked_create = nav.chat(
        user_id="advice_only_user",
        message="I want to open a small restaurant in Cairo",
        autonomy_mode="advice_only",
    )
    assert blocked_create["mode"] == "advice_only_blocked"
    assert blocked_create["case_id"] is None
    with pg_db.session() as session:
        cases = list(
            session.execute(
                select(BusinessCase).where(BusinessCase.user_id == "advice_only_user")
            ).scalars()
        )
    assert cases == []

    planned = nav.chat(
        user_id="advice_only_user",
        message="I want to open a small restaurant in Cairo",
    )
    assert planned["mode"] == "workflow"
    case_id = planned["case_id"]

    blocked_update = nav.chat(
        user_id="advice_only_user",
        case_id=case_id,
        message="I finished the lease proof of date stamp",
        autonomy_mode="advice_only",
    )
    assert blocked_update["mode"] == "advice_only_blocked"
    assert blocked_update["case_id"] == case_id


def test_advice_only_mode_still_answers_grounded_questions(pg_db: DatabaseManager) -> None:
    nav = ConversationalNavigator(db=pg_db)
    response = nav.chat(
        user_id="advice_qa_user",
        message="What steps are needed to open a small business in Egypt?",
        autonomy_mode="advice_only",
    )
    assert response["mode"] == "qa"
    assert response["run_result"]["citations"]


def test_failed_search_returns_a_recoverable_user_message(pg_db: DatabaseManager, monkeypatch) -> None:
    nav = ConversationalNavigator(db=pg_db)
    monkeypatch.setattr(
        nav.tools,
        "call",
        lambda *_args, **_kwargs: ToolResult(
            ok=False,
            tool_name="official_document_search",
            error=ToolError(code="TEMPORARY_FAILURE", message="synthetic failure", retryable=True),
        ),
    )
    response = nav.chat(
        user_id="search_failure_user",
        message="What documents do I need for an ETA Tax Card?",
        autonomy_mode="advice_only",
    )
    assert response["mode"] == "qa_tool_error"
    assert "try again" in response["reply"].lower()
    assert response["run_result"]["tool_error"]["code"] == "TEMPORARY_FAILURE"
