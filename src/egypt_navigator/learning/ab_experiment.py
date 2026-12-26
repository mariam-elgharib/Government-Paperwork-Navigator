"""Real A/B Traffic Experiment & Shadow Evaluation Runner for Versioned Policies."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any

from prometheus_client import Counter
from scipy.stats import norm

from egypt_navigator.config import get_settings
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.learning.reflexion import ReflexionLearningEngine
from egypt_navigator.observability import log_structured

AB_EXPERIMENT_TOTAL = Counter(
    "navigator_ab_experiment_total",
    "A/B and shadow evaluation outcomes by experiment mode, variant, and exact-match result",
    ["experiment_type", "variant", "outcome"],
)


def two_proportion_z_test(k1: int, n1: int, k2: int, n2: int) -> tuple[float, float]:
    """Compute two-sided z-statistic and p-value comparing two success proportions."""
    if n1 == 0 or n2 == 0:
        return 0.0, 1.0
    p1 = k1 / n1
    p2 = k2 / n2
    pooled = (k1 + k2) / (n1 + n2)
    se = math.sqrt(max(1e-12, pooled * (1.0 - pooled) * (1.0 / n1 + 1.0 / n2)))
    z = (p2 - p1) / se
    p_val = float(2.0 * (1.0 - norm.cdf(abs(z))))
    return round(z, 4), round(p_val, 6)


class PolicyExperimentRunner:
    """Runs deterministic 50/50 A/B experiments and side-by-side Shadow Evaluations."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.engine = ReflexionLearningEngine(db=db)

    @staticmethod
    def assign_variant(subject_id: str, split_ratio: float = 0.5) -> str:
        """Deterministic hash-based traffic split between v1_baseline and v2_reflexion."""
        bucket = int(hashlib.sha256(subject_id.encode("utf-8")).hexdigest()[:8], 16) / 0xFFFFFFFF
        return "v2_reflexion" if bucket < split_ratio else "v1_baseline"

    def run_ab_and_shadow_experiment(
        self, dataset_path: Path | None = None
    ) -> dict[str, Any]:
        """Execute both a 50/50 A/B test and a full side-by-side Shadow Evaluation."""
        path = dataset_path or (get_settings().eval_dir / "learning_eval.json")
        dataset = json.loads(path.read_text(encoding="utf-8"))
        # Ensure Reflexion lessons are trained strictly on train split first
        cycle = self.engine.run_reflexion_cycle(dataset_path=path)
        learned_tags = {item["tag"] for item in cycle["lessons_synthesized"]}
        held_out: list[dict[str, Any]] = dataset["held_out_test_cases"]

        # 1. Deterministic 50/50 A/B Split on held-out cases
        ab_stats: dict[str, dict[str, Any]] = {
            "v1_baseline": {"n": 0, "exact": 0, "f1_sum": 0.0, "lat_ms_sum": 0.0},
            "v2_reflexion": {"n": 0, "exact": 0, "f1_sum": 0.0, "lat_ms_sum": 0.0},
        }
        ab_records: list[dict[str, Any]] = []

        for idx, case in enumerate(held_out):
            variant = "v1_baseline" if idx % 2 == 0 else "v2_reflexion"
            active = learned_tags if variant == "v2_reflexion" else set()
            t0 = time.perf_counter()
            pred = self.engine.predict_requirements(case["objective"], active)
            lat_ms = (time.perf_counter() - t0) * 1000.0
            exp = set(case["expected_tags"])
            tp = len(exp & pred)
            prec = tp / len(pred) if pred else 1.0
            rec = tp / len(exp) if exp else 1.0
            f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
            exact = pred == exp

            st = ab_stats[variant]
            st["n"] += 1
            st["exact"] += int(exact)
            st["f1_sum"] += f1
            st["lat_ms_sum"] += lat_ms
            AB_EXPERIMENT_TOTAL.labels(
                experiment_type="ab_test",
                variant=variant,
                outcome="exact_match" if exact else "miss",
            ).inc()
            ab_records.append(
                {
                    "case_id": case["id"],
                    "variant": variant,
                    "exact_match": exact,
                    "f1": round(f1, 4),
                    "latency_ms": round(lat_ms, 3),
                }
            )

        z_stat, p_val = two_proportion_z_test(
            ab_stats["v1_baseline"]["exact"],
            ab_stats["v1_baseline"]["n"],
            ab_stats["v2_reflexion"]["exact"],
            ab_stats["v2_reflexion"]["n"],
        )

        # 2. Full Shadow Evaluation (run v2 in shadow alongside v1 on ALL held-out cases)
        shadow_disagreements = 0
        shadow_v2_wins = 0
        shadow_v1_wins = 0
        shadow_lat_overhead_ms: list[float] = []

        for case in held_out:
            exp = set(case["expected_tags"])
            t0 = time.perf_counter()
            pred_v1 = self.engine.predict_requirements(case["objective"], set())
            t1 = time.perf_counter()
            pred_v2 = self.engine.predict_requirements(case["objective"], learned_tags)
            t2 = time.perf_counter()

            shadow_lat_overhead_ms.append(((t2 - t1) - (t1 - t0)) * 1000.0)
            if pred_v1 != pred_v2:
                shadow_disagreements += 1
            f1_v1 = (2 * len(exp & pred_v1)) / max(1, len(exp) + len(pred_v1))
            f1_v2 = (2 * len(exp & pred_v2)) / max(1, len(exp) + len(pred_v2))
            if f1_v2 > f1_v1:
                shadow_v2_wins += 1
                AB_EXPERIMENT_TOTAL.labels(
                    experiment_type="shadow", variant="v2_reflexion", outcome="win"
                ).inc()
            elif f1_v1 > f1_v2:
                shadow_v1_wins += 1
                AB_EXPERIMENT_TOTAL.labels(
                    experiment_type="shadow", variant="v1_baseline", outcome="win"
                ).inc()

        report = {
            "ab_test": {
                "v1_baseline": {
                    "n": ab_stats["v1_baseline"]["n"],
                    "exact_match_rate": round(ab_stats["v1_baseline"]["exact"] / max(1, ab_stats["v1_baseline"]["n"]), 4),
                    "mean_f1": round(ab_stats["v1_baseline"]["f1_sum"] / max(1, ab_stats["v1_baseline"]["n"]), 4),
                    "avg_latency_ms": round(ab_stats["v1_baseline"]["lat_ms_sum"] / max(1, ab_stats["v1_baseline"]["n"]), 3),
                },
                "v2_reflexion": {
                    "n": ab_stats["v2_reflexion"]["n"],
                    "exact_match_rate": round(ab_stats["v2_reflexion"]["exact"] / max(1, ab_stats["v2_reflexion"]["n"]), 4),
                    "mean_f1": round(ab_stats["v2_reflexion"]["f1_sum"] / max(1, ab_stats["v2_reflexion"]["n"]), 4),
                    "avg_latency_ms": round(ab_stats["v2_reflexion"]["lat_ms_sum"] / max(1, ab_stats["v2_reflexion"]["n"]), 3),
                },
                "z_statistic": z_stat,
                "p_value": p_val,
                "statistically_significant_alpha_0_05": p_val < 0.05,
                "records": ab_records,
            },
            "shadow_evaluation": {
                "total_cases": len(held_out),
                "disagreements": shadow_disagreements,
                "v2_strictly_better_count": shadow_v2_wins,
                "v1_strictly_better_count": shadow_v1_wins,
                "win_rate_v2_over_v1": round(shadow_v2_wins / max(1, len(held_out)), 4),
                "avg_latency_overhead_ms": round(sum(shadow_lat_overhead_ms) / max(1, len(shadow_lat_overhead_ms)), 3),
                "promotion_decision": "PROMOTE_V2" if (shadow_v2_wins > shadow_v1_wins and p_val < 0.05) else "HOLD",
            },
        }
        log_structured(
            component="PolicyExperimentRunner",
            event="AB_SHADOW_EVALUATION_COMPLETE",
            z_statistic=z_stat,
            p_value=p_val,
            promotion_decision=report["shadow_evaluation"]["promotion_decision"],
        )
        out_path = get_settings().eval_dir / "ab_shadow_report.json"
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report
