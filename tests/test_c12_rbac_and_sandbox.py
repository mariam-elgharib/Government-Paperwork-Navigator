"""Tests verifying C12 least-privilege per-agent tool RBAC, file sandboxing, and secret hygiene."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from egypt_navigator.agents.orchestrator import MainOrchestratorAgent
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.tools.registry import AGENT_TOOL_ALLOWLIST, ToolRegistry

ROOT = Path(__file__).resolve().parents[1]


def test_least_privilege_rbac_enforced_across_all_agents(pg_db: DatabaseManager) -> None:
    tools = ToolRegistry(db=pg_db)
    orch = MainOrchestratorAgent(db=pg_db, tools=tools)

    # 1. ResearchAgent can ONLY call official_document_search
    assert orch.research_agent.tools.list_tools() == ["official_document_search"]
    denied_portal = orch.research_agent.tools.call(
        "simulated_government_portal",
        {
            "user_id": "u1",
            "case_id": "c1",
            "authority": "ETA",
            "application_type": "tax_card",
            "legal_form": "sole_proprietorship",
            "human_approved": True,
        },
    )
    assert denied_portal.ok is False
    assert denied_portal.error is not None
    assert denied_portal.error.code == "PERMISSION_DENIED"

    # 2. DocumentVerificationAgent cannot touch simulated_government_portal or notification_simulator
    assert set(orch.verification_agent.tools.list_tools()) == {
        "pdf_document_extractor",
        "ocr_document_reader",
        "document_requirement_checker",
    }
    denied_notif = orch.verification_agent.tools.call(
        "notification_simulator",
        {"user_id": "u1", "case_id": "c1", "title": "x", "message": "y"},
    )
    assert denied_notif.ok is False
    assert denied_notif.error is not None
    assert denied_notif.error.code == "PERMISSION_DENIED"

    # 3. PlanningAgent cannot read files or call simulated_government_portal
    assert set(orch.planning_agent.tools.list_tools()) == {
        "application_checklist_generator",
        "procedural_dependency_planner",
    }
    denied_pdf = orch.planning_agent.tools.call(
        "pdf_document_extractor", {"file_path": str(ROOT / "data" / "synthetic_docs" / "synthetic_national_id_valid.pdf")}
    )
    assert denied_pdf.ok is False
    assert denied_pdf.error is not None
    assert denied_pdf.error.code == "PERMISSION_DENIED"

    # 4. ComplianceSecurityAgent has zero direct tool execution privileges
    assert AGENT_TOOL_ALLOWLIST["ComplianceSecurityAgent"] == frozenset()
    denied_comp = tools.call("official_document_search", {"query": "GAFI"}, caller_agent="ComplianceSecurityAgent")
    assert denied_comp.ok is False
    assert denied_comp.error is not None
    assert denied_comp.error.code == "PERMISSION_DENIED"


def test_file_tools_enforce_filesystem_sandboxing(pg_db: DatabaseManager) -> None:
    tools = ToolRegistry(db=pg_db)

    # Attempt path traversal / reading outside sandboxed directories (e.g., pyproject.toml or .env)
    traversal_res = tools.call("pdf_document_extractor", {"file_path": str(ROOT / "pyproject.toml")})
    assert traversal_res.ok is False
    assert traversal_res.error is not None
    assert "SANDBOX_VIOLATION" in traversal_res.error.message

    null_byte_res = tools.call("ocr_document_reader", {"file_path": "synthetic_national_id_scan.png\x00.txt"})
    assert null_byte_res.ok is False
    assert null_byte_res.error is not None
    assert "SANDBOX_VIOLATION" in null_byte_res.error.message


def test_secret_scanner_passes_cleanly() -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_git_secrets.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    rep = json.loads((ROOT / "data" / "eval" / "secret_scan_report.json").read_text(encoding="utf-8"))
    assert rep["passed"] is True
    assert rep["secret_findings_count"] == 0
    assert rep["gitignore_protects_env"] is True
