"""Phase 5 tests: live memory wiring, live Reflexion lesson loading, quota eviction, and A/B + Shadow experiments."""

from __future__ import annotations

from egypt_navigator.agents.orchestrator import MainOrchestratorAgent
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.learning.ab_experiment import PolicyExperimentRunner
from egypt_navigator.learning.reflexion import ReflexionLearningEngine
from egypt_navigator.memory.manager import MemoryManager


def test_live_memory_and_reflexion_lessons_wired_into_orchestrator_and_planner(pg_db: DatabaseManager) -> None:
    # 1. Train Reflexion so PromptVersion v2_reflexion & 10 ReflexionLessons exist in PostgreSQL
    learning = ReflexionLearningEngine(db=pg_db)
    learning.run_reflexion_cycle()

    # 2. Seed a user's long-term memory with a completed step + prior error correction
    mem = MemoryManager(db=pg_db)
    mem.ensure_user("wired_user")
    mem.write(
        user_id="wired_user",
        category="completed_step",
        content="User previously obtained Real Estate Publicity proof of date stamp on lease.",
        structured_data={"step_id": "real_estate_proof_of_date"},
        confidence=1.0,
    )
    mem.write(
        user_id="wired_user",
        category="error_correction",
        content="Previously warned user that Law 141 of 2004 is superseded by Law 152 of 2020.",
        confidence=1.0,
    )

    # 3. Run orchestrator in a NEW case for that user -> must actively load lessons & memories!
    orch = MainOrchestratorAgent(db=pg_db)
    out = orch.run_case(
        user_id="wired_user",
        objective="Open a sole proprietorship retail shop in Cairo with 400,000 EGP turnover.",
    )

    assert out["prompt_version"] == "v2_reflexion"
    assert out["active_lessons_count"] >= 8
    assert out["recalled_memories_count"] >= 2
    assert out["roadmap"]["applied_reflexion_lessons_count"] >= 8
    assert len(out["roadmap"]["recalled_memories_applied"]) >= 1
    assert len(out["research_findings"]["prior_memories_used"]) >= 1

    # Verify remembered completed step actually marked real_estate_proof_of_date COMPLETED and unlocked eta_tax_card!
    steps_by_id = {s["step_id"]: s for s in out["roadmap"]["steps"]}
    assert steps_by_id["real_estate_proof_of_date"]["status"] == "COMPLETED"
    assert steps_by_id["eta_tax_card"]["status"] == "READY"


def test_memory_bm25_retrieval_and_quota_eviction(pg_db: DatabaseManager) -> None:
    mem = MemoryManager(db=pg_db)
    mem.ensure_user("quota_user")
    # Write 55 distinct entries in one category (default quota = 50)
    for i in range(55):
        mem.write(
            user_id="quota_user",
            category="verified_fact",
            content=f"Egyptian business compliance fact number {i} about ETA registration.",
            confidence=0.9,
        )
    all_entries = mem.retrieve(user_id="quota_user", categories=["verified_fact"], top_k=100)
    assert len(all_entries) == 50

    # Write a specific target memory and verify BM25 ranks it #1
    mem.write(
        user_id="quota_user",
        category="source_ref",
        content="GAFI One-Person Company requires accredited bank capital deposit certificate.",
        source_doc_ids=["gafi_opc_v2"],
        confidence=0.98,
    )
    hits = mem.retrieve(user_id="quota_user", query="bank capital deposit certificate OPC", top_k=3)
    assert hits[0].source_doc_ids == ["gafi_opc_v2"]


def test_ab_and_shadow_experiment_statistical_significance(pg_db: DatabaseManager) -> None:
    runner = PolicyExperimentRunner(db=pg_db)
    rep = runner.run_ab_and_shadow_experiment()

    ab = rep["ab_test"]
    sh = rep["shadow_evaluation"]
    assert ab["v2_reflexion"]["exact_match_rate"] > ab["v1_baseline"]["exact_match_rate"]
    assert ab["statistically_significant_alpha_0_05"] is True
    assert ab["p_value"] < 0.05
    assert sh["v2_strictly_better_count"] > sh["v1_strictly_better_count"]
    assert sh["promotion_decision"] == "PROMOTE_V2"
