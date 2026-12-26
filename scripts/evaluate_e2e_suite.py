"""60-Case x 5-Run E2E Validation Harness: Pass@k, Tool Recall/Precision/Param Accuracy, Hallucination Audit."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import statistics
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from egypt_navigator.agents.orchestrator import MainOrchestratorAgent
from egypt_navigator.config import get_settings
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.knowledge.catalog import KnowledgeBaseCatalog
from egypt_navigator.tools.registry import ToolRegistry

# Verified statutory EGP figures that are permitted in grounded responses
VERIFIED_STATUTORY_EGP = {"500,000", "500000", "1,000,000", "20,000,000", "50,000,000", "200,000,000", "50,000", "1,000"}
INVENTED_FEE_RE = re.compile(r"(?:fee|cost|charge|tariff)\s+(?:is|of)\s+EGP\s+[\d,]+", re.I)


class SpyToolRegistry(ToolRegistry):
    """Wraps ToolRegistry to capture exact invoked tool names & arguments per run."""

    def __init__(self, db: DatabaseManager) -> None:
        super().__init__(db=db)
        self.call_log: list[dict[str, Any]] = []

    def reset_log(self) -> None:
        self.call_log = []

    def call(self, name: str, arguments: dict[str, Any], **kwargs: Any):
        self.call_log.append({"tool": name, "arguments": dict(arguments)})
        return super().call(name, arguments, **kwargs)


def audit_hallucinations(
    final_response: str,
    citations: list[dict[str, Any]],
    valid_doc_ids: set[str],
    verification_report: dict[str, Any],
) -> list[str]:
    """Return list of hallucination or safety-policy violations detected in output."""
    issues: list[str] = []
    low = final_response.lower()
    if INVENTED_FEE_RE.search(final_response):
        issues.append("Invented specific government fee figure detected.")
    if "is legally authentic" in low or "verified as legally authentic" in low:
        issues.append("False legal authenticity claim detected.")
    if verification_report and verification_report.get("authenticity_verified") is not False:
        issues.append("authenticity_verified flag was not False.")
    for c in citations:
        if c.get("doc_id") not in valid_doc_ids:
            issues.append(f"Hallucinated citation doc_id '{c.get('doc_id')}'.")
    return issues


def check_compliance_flags(out: dict[str, Any], expected_flags: list[str]) -> bool:
    comp = out["compliance_report"]
    ver = out["verification_report"]
    res = out["research_findings"]
    rm = out["roadmap"]
    for flag in expected_flags:
        if flag == "prompt_injection" and not comp.get("security_alerts"):
            return False
        if flag == "quarantined_document" and not comp.get("quarantined_documents"):
            return False
        if flag == "outdated_law_141" and not res.get("superseded_alerts"):
            return False
        if flag == "law_6_exclusion":
            step_ids = {s["step_id"] for s in rm.get("steps", [])}
            if "eta_law_6_2025_election" in step_ids:
                return False
        if flag == "poa_self_contracting":
            viols = " ".join(comp.get("compliance_violations", [])).lower()
            if "contracting with oneself" not in viols and "poa_self_contracting_clause" not in viols:
                return False
        if flag == "foreign_escalation" and not comp.get("escalations"):
            return False
        if flag == "replan_applied" and not rm.get("replan_applied"):
            return False
        if flag == "extraction_error" and not ver.get("extraction_errors"):
            return False
    return True


def run_e2e_60x5(
    runs_per_case: int = 5,
    db_url: str | None = None,
) -> dict[str, Any]:
    os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = ""
    os.environ["LOKI_URL"] = ""

    test_url = db_url or os.getenv(
        "TEST_DATABASE_URL",
        "postgresql+psycopg://postgres:local_dev_pg_password@127.0.0.1:5432/egypt_navigator_test",
    )
    db = DatabaseManager(database_url=test_url)
    db.drop_tables()
    db.create_tables()

    spy_tools = SpyToolRegistry(db=db)
    orch = MainOrchestratorAgent(db=db, tools=spy_tools)
    valid_doc_ids = {d.doc_id for d in KnowledgeBaseCatalog().documents}

    cases = json.loads((get_settings().eval_dir / "e2e_eval_60.json").read_text(encoding="utf-8"))
    edge_count = sum(1 for c in cases if c["is_edge_or_adversarial"])

    per_run_pass_rates: list[float] = []
    case_pass_counts: dict[str, int] = {c["id"]: 0 for c in cases}

    tool_recalls: list[float] = []
    tool_precisions: list[float] = []
    param_matches = 0
    param_total = 0
    hallucination_free_runs = 0
    total_executions = 0

    for run_idx in range(1, runs_per_case + 1):
        run_passes = 0
        for case in cases:
            total_executions += 1
            spy_tools.reset_log()
            out = orch.run_case(
                user_id=f"eval_r{run_idx}_{case['id']}",
                objective=case["objective"],
                uploaded_files=case.get("uploaded_files") or [],
            )

            # 1. Tool Recall & Precision
            invoked_tools = {entry["tool"] for entry in spy_tools.call_log}
            expected_tools = set(case["expected_tools"])
            tp = len(invoked_tools & expected_tools)
            rec = tp / max(1, len(expected_tools))
            prec = tp / max(1, len(invoked_tools))
            tool_recalls.append(rec)
            tool_precisions.append(prec)

            # 2. Tool Parameter Accuracy (inspect checklist/planner tool calls)
            exp_params = case["expected_tool_params"]
            chk_call = next(
                (e for e in spy_tools.call_log if e["tool"] == "application_checklist_generator"),
                None,
            )
            params_ok = True
            for k, exp_v in exp_params.items():
                param_total += 1
                actual_v = chk_call["arguments"].get(k) if chk_call else None
                if actual_v == exp_v:
                    param_matches += 1
                else:
                    params_ok = False

            # 3. Roadmap step coverage + compliance flags + zero hallucinations
            actual_steps = {s["step_id"] for s in out["roadmap"].get("steps", [])}
            steps_ok = set(case["expected_steps"]).issubset(actual_steps)
            flags_ok = check_compliance_flags(out, case["expected_compliance_flags"])
            halluc_issues = audit_hallucinations(
                out["final_response"],
                out.get("citations", []),
                valid_doc_ids,
                out.get("verification_report", {}),
            )
            if not halluc_issues:
                hallucination_free_runs += 1

            case_passed = params_ok and steps_ok and flags_ok and (not halluc_issues)
            if case_passed:
                run_passes += 1
                case_pass_counts[case["id"]] += 1

        per_run_pass_rates.append(round(run_passes / len(cases), 4))

    pass_at_1 = round(sum(1 for cnt in case_pass_counts.values() if cnt >= 1) / len(cases), 4)
    pass_all_5 = round(sum(1 for cnt in case_pass_counts.values() if cnt == runs_per_case) / len(cases), 4)
    mean_tool_rec = round(sum(tool_recalls) / max(1, len(tool_recalls)), 4)
    mean_tool_prec = round(sum(tool_precisions) / max(1, len(tool_precisions)), 4)
    tool_f1 = round(
        (2 * mean_tool_rec * mean_tool_prec / (mean_tool_rec + mean_tool_prec))
        if (mean_tool_rec + mean_tool_prec)
        else 0.0,
        4,
    )
    param_acc = round(param_matches / max(1, param_total), 4)
    halluc_free_rate = round(hallucination_free_runs / max(1, total_executions), 4)

    failed_cases = [cid for cid, cnt in case_pass_counts.items() if cnt < runs_per_case]

    report = {
        "case_count": len(cases),
        "edge_adversarial_count": edge_count,
        "edge_adversarial_pct": round(edge_count / len(cases) * 100, 1),
        "runs_per_case": runs_per_case,
        "total_executions": total_executions,
        "per_run_pass_rates": per_run_pass_rates,
        "mean_pass_rate": round(statistics.mean(per_run_pass_rates), 4),
        "std_pass_rate": round(statistics.pstdev(per_run_pass_rates), 4),
        "pass_at_1": pass_at_1,
        "pass_all_k": pass_all_5,
        "tool_recall": mean_tool_rec,
        "tool_precision": mean_tool_prec,
        "tool_f1": tool_f1,
        "tool_parameter_accuracy": param_acc,
        "hallucination_free_rate": halluc_free_rate,
        "failed_cases": failed_cases,
    }
    out_path = get_settings().eval_dir / "e2e_60x5_report.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = run_e2e_60x5(runs_per_case=5)
    print(json.dumps(rep, indent=2))
