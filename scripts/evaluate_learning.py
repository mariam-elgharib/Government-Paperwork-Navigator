"""Run measurable Reflexion learning evaluation (Before v1 vs After v2 on held-out test split)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from egypt_navigator.config import get_settings
from egypt_navigator.db.session import get_db_manager
from egypt_navigator.learning.reflexion import ReflexionLearningEngine


def main() -> None:
    db = get_db_manager()
    db.create_tables()
    engine = ReflexionLearningEngine(db=db)
    report = engine.run_reflexion_cycle()

    out_path = get_settings().eval_dir / "learning_report.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    b = report["before_v1_held_out"]
    a = report["after_v2_held_out"]
    d = report["improvement_delta_held_out"]
    print(
        f"Reflexion Learning Evaluation (Train={report['train_case_count']}, Held-Out={report['held_out_test_case_count']}):\n"
        f"  Lessons synthesized from train errors: {report['lessons_synthesized_count']}\n"
        f"  BEFORE (v1 baseline)  -> Precision={b['precision']:.4f}, Recall={b['recall']:.4f}, F1={b['f1']:.4f}, ExactMatch={b['exact_match_rate']:.4f}\n"
        f"  AFTER  (v2 reflexion) -> Precision={a['precision']:.4f}, Recall={a['recall']:.4f}, F1={a['f1']:.4f}, ExactMatch={a['exact_match_rate']:.4f}\n"
        f"  DELTA  (v2 - v1)      -> Precision={d['precision_delta']:+.4f}, Recall={d['recall_delta']:+.4f}, F1={d['f1_delta']:+.4f}, ExactMatch={d['exact_match_delta']:+.4f}\n"
        f"Saved full report to {out_path}"
    )


if __name__ == "__main__":
    main()
