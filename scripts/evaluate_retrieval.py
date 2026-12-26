"""Evaluate Knowledge Base Hybrid Retriever using Recall@k (k=1,3,5,10) and MRR on >=30 queries."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from egypt_navigator.config import get_settings
from egypt_navigator.knowledge.retriever import HybridDocumentRetriever


def evaluate_retrieval(queries_path: Path | None = None) -> dict[str, Any]:
    settings = get_settings()
    qpath = queries_path or (settings.eval_dir / "retrieval_queries.json")
    queries: list[dict[str, Any]] = json.loads(qpath.read_text(encoding="utf-8"))
    retriever = HybridDocumentRetriever()

    ks = (1, 3, 5, 10)
    recall_sums = {k: 0.0 for k in ks}
    mrr_sum = 0.0
    per_query: list[dict[str, Any]] = []

    for item in queries:
        relevant = set(item["relevant_doc_ids"])
        hits = retriever.search(
            query=item["query"],
            top_k=10,
            include_superseded=("141" in item["query"]),
        )
        ranked_ids = [h.document.doc_id for h in hits]

        rr = 0.0
        for idx, doc_id in enumerate(ranked_ids, start=1):
            if doc_id in relevant:
                rr = 1.0 / idx
                break
        mrr_sum += rr

        q_recalls: dict[str, float] = {}
        for k in ks:
            found = len(relevant & set(ranked_ids[:k]))
            rec = found / max(1, len(relevant))
            recall_sums[k] += rec
            q_recalls[f"recall@{k}"] = round(rec, 4)

        per_query.append(
            {
                "id": item["id"],
                "query": item["query"],
                "relevant": sorted(relevant),
                "top_5_retrieved": ranked_ids[:5],
                "reciprocal_rank": round(rr, 4),
                **q_recalls,
            }
        )

    n = max(1, len(queries))
    summary = {
        "query_count": len(queries),
        "recall@1": round(recall_sums[1] / n, 4),
        "recall@3": round(recall_sums[3] / n, 4),
        "recall@5": round(recall_sums[5] / n, 4),
        "recall@10": round(recall_sums[10] / n, 4),
        "mrr": round(mrr_sum / n, 4),
        "per_query": per_query,
    }
    return summary


if __name__ == "__main__":
    report = evaluate_retrieval()
    out_path = get_settings().eval_dir / "retrieval_report.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"Retrieval Evaluation ({report['query_count']} queries):\n"
        f"  Recall@1  = {report['recall@1']:.4f}\n"
        f"  Recall@3  = {report['recall@3']:.4f}\n"
        f"  Recall@5  = {report['recall@5']:.4f}\n"
        f"  Recall@10 = {report['recall@10']:.4f}\n"
        f"  MRR       = {report['mrr']:.4f}\n"
        f"Saved full report to {out_path}"
    )
