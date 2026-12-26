"""Tests verifying Retrieval Recall@k (>=30 queries) and measurable Reflexion Learning improvement."""

from __future__ import annotations

import json

from egypt_navigator.config import get_settings
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.knowledge.retriever import HybridDocumentRetriever
from egypt_navigator.learning.reflexion import ReflexionLearningEngine


def test_retrieval_recall_at_k_over_at_least_30_queries() -> None:
    qpath = get_settings().eval_dir / "retrieval_queries.json"
    queries = json.loads(qpath.read_text(encoding="utf-8"))
    assert len(queries) >= 30

    retriever = HybridDocumentRetriever()
    recall_at_3 = 0.0
    recall_at_5 = 0.0
    for q in queries:
        rel = set(q["relevant_doc_ids"])
        hits = retriever.search(
            q["query"], top_k=5, include_superseded=("141" in q["query"])
        )
        ranked = [h.document.doc_id for h in hits]
        recall_at_3 += len(rel & set(ranked[:3])) / len(rel)
        recall_at_5 += len(rel & set(ranked[:5])) / len(rel)

    r3 = recall_at_3 / len(queries)
    r5 = recall_at_5 / len(queries)
    assert r3 >= 0.85, f"Expected Recall@3 >= 0.85, got {r3:.4f}"
    assert r5 >= 0.90, f"Expected Recall@5 >= 0.90, got {r5:.4f}"


def test_measurable_reflexion_learning_improvement_on_held_out_data(pg_db: DatabaseManager) -> None:
    engine = ReflexionLearningEngine(db=pg_db)
    report = engine.run_reflexion_cycle()

    assert report["train_case_count"] >= 10
    assert report["held_out_test_case_count"] >= 10
    assert report["lessons_synthesized_count"] >= 8

    before = report["before_v1_held_out"]
    after = report["after_v2_held_out"]
    delta = report["improvement_delta_held_out"]

    assert after["recall"] > before["recall"]
    assert after["f1"] > before["f1"]
    assert after["exact_match_rate"] > before["exact_match_rate"]
    assert delta["f1_delta"] >= 0.15
    assert after["f1"] >= 0.95
