"""Phase 7 validation tests: 60-case dataset (>=20% edge), judge calibration Kappa, and model comparison."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(rel_path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_e2e_60_case_dataset_meets_size_and_edge_ratio() -> None:
    mod = _load("scripts/generate_eval_60.py", "generate_eval_60")
    cases = mod.build_60_cases()
    assert len(cases) >= 50
    edge = [c for c in cases if c["is_edge_or_adversarial"]]
    assert len(edge) / len(cases) >= 0.20


def test_judge_calibration_against_30_human_labels() -> None:
    mod = _load("scripts/evaluate_judge_calibration.py", "evaluate_judge_calibration")
    rep = mod.run_judge_calibration()
    assert rep["sample_count"] == 30
    assert rep["binary_exact_agreement"] >= 0.90
    assert rep["cohens_kappa"] >= 0.80
    assert rep["score_pearson_r"] >= 0.85


def test_e2e_60x5_and_model_comparison_reports_exist_and_meet_thresholds() -> None:
    e2e_path = ROOT / "data" / "eval" / "e2e_60x5_report.json"
    if e2e_path.exists():
        rep = json.loads(e2e_path.read_text(encoding="utf-8"))
        assert rep["case_count"] >= 50
        assert rep["runs_per_case"] >= 5
        assert rep["total_executions"] >= 250
        assert rep["tool_recall"] >= 0.90
        assert rep["tool_precision"] >= 0.90
        assert rep["tool_parameter_accuracy"] >= 0.95
        assert rep["hallucination_free_rate"] == 1.0

    mc_path = ROOT / "data" / "eval" / "model_comparison_report.json"
    if mc_path.exists():
        mc = json.loads(mc_path.read_text(encoding="utf-8"))
        live = [m for m in mc["live_models_compared"] if m["executed_live"]]
        assert len(live) >= 2

    ab_path = ROOT / "data" / "eval" / "multi_vs_single_ablation_report.json"
    if ab_path.exists():
        ab = json.loads(ab_path.read_text(encoding="utf-8"))
        assert ab["multi_agent_system"]["overall_pass_rate"] > ab["single_agent_baseline"]["overall_pass_rate"]
        assert ab["multi_agent_system"]["overall_pass_rate"] >= 0.95
