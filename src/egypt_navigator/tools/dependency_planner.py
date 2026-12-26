"""Tool 6: NetworkX DAG procedural dependency planner with dynamic replanning."""

from __future__ import annotations

from typing import Any

import networkx as nx
from pydantic import BaseModel, Field

from egypt_navigator.tools.base import BaseTool
from egypt_navigator.tools.checklist_generator import REGULATED_SECTORS


class ReplanEvent(BaseModel):
    event_type: str = Field(..., pattern="^(missing_document|application_rejected|requirement_changed)$")
    target_step_id: str
    reason: str
    remediation_action: str


class DependencyPlannerInput(BaseModel):
    legal_form: str = Field(..., pattern="^(sole_proprietorship|one_person_company|llc)$")
    activity_type: str = "general_commercial"
    has_physical_shop: bool = True
    estimated_annual_turnover_egp: float = Field(default=400000.0, ge=0.0)
    has_foreign_founders: bool = False
    uses_agent_poa: bool = False
    has_employees: bool = False
    is_importer_or_exporter: bool = False
    completed_steps: list[str] = Field(default_factory=list)
    replan_events: list[ReplanEvent] = Field(default_factory=list)


class ProceduralDependencyPlannerTool(BaseTool[DependencyPlannerInput]):
    name = "procedural_dependency_planner"
    description = (
        "Builds a directed acyclic graph (DAG) of Egyptian business establishment steps, "
        "resolves legal prerequisites via topological sort, tracks completed/ready/blocked "
        "steps, and dynamically injects remediation steps when documents are missing or applications are rejected."
    )
    input_model = DependencyPlannerInput

    def _run(self, params: DependencyPlannerInput) -> dict[str, Any]:
        graph = nx.DiGraph()

        def add_step(
            step_id: str,
            title: str,
            authority: str,
            source_doc_id: str,
            est_days: str,
            deadline_note: str = "",
            depends_on: list[str] | None = None,
        ) -> None:
            graph.add_node(
                step_id,
                title=title,
                authority=authority,
                source_doc_id=source_doc_id,
                est_days=est_days,
                deadline_note=deadline_note,
            )
            for dep in depends_on or []:
                if dep in graph:
                    graph.add_edge(dep, step_id)

        # Step 1: Lease proof of date / PoA
        if params.has_physical_shop or params.legal_form == "sole_proprietorship":
            add_step(
                "real_estate_proof_of_date",
                "Obtain Real Estate Publicity 'Proof of Date' (إثبات تاريخ) on Lease/Deed",
                "MOJ_REAL_ESTATE_PUBLICITY",
                "real_estate_publicity_proof_of_date_v1",
                "1-2 business days",
                "Mandatory prerequisite before ETA Tax Card & ITDA Commercial Register.",
            )

        if params.uses_agent_poa:
            add_step(
                "mechanized_poa_issuance",
                "Issue Mechanized Power of Attorney (توكيل رسمي مميكن) with required clauses",
                "MOJ_REAL_ESTATE_PUBLICITY",
                "gafi_llc_v2" if params.legal_form == "llc" else "gafi_sole_proprietorship_v2",
                "1 business day",
            )

        if params.activity_type in REGULATED_SECTORS:
            reg_auth, reg_desc = REGULATED_SECTORS[params.activity_type]
            add_step(
                "sector_prior_approval",
                f"Secure Prior Sector Approval ({reg_auth}: {reg_desc})",
                reg_auth,
                "sector_prior_approvals_v1",
                "Varies by regulator (confirm locally)",
            )

        if params.has_foreign_founders:
            add_step(
                "foreign_security_inquiry",
                "Prepare Foreign Founder Security Inquiry Form (استعلام أمني)",
                "GAFI",
                "gafi_llc_v2",
                "1-3 business days to prepare",
            )

        # Legal-form specific incorporation path
        cr_node_id = ""
        tax_node_id = ""

        if params.legal_form == "sole_proprietorship":
            eta_deps = []
            if "real_estate_proof_of_date" in graph:
                eta_deps.append("real_estate_proof_of_date")
            if "mechanized_poa_issuance" in graph:
                eta_deps.append("mechanized_poa_issuance")

            add_step(
                "eta_tax_card",
                "Open Tax File & Obtain Tax Card (البطاقة الضريبية) + Site Inspection",
                "ETA",
                "eta_tax_card_v2",
                "3-7 business days (inspection ~24-48h)",
                "Apply within 30 days of starting activity; renew Tax Card every 5 years.",
                depends_on=eta_deps,
            )
            tax_node_id = "eta_tax_card"

            add_step(
                "chamber_of_commerce_cert",
                "Obtain Chamber of Commerce Certificate of Practice (شهادة مزاولة التجارة)",
                "CHAMBER_OF_COMMERCE",
                "chamber_of_commerce_practice_v1",
                "1-2 business days",
                "Renew Chamber of Commerce membership annually.",
                depends_on=["eta_tax_card"],
            )

            itda_deps = ["eta_tax_card", "chamber_of_commerce_cert"]
            if "sector_prior_approval" in graph:
                itda_deps.append("sector_prior_approval")
            add_step(
                "itda_commercial_register",
                "Issue Commercial Register (السجل التجاري) via ITDA",
                "ITDA",
                "itda_commercial_register_sole_v2",
                "1-3 business days",
                "Renew Commercial Register every 5 years under Law 34/1976.",
                depends_on=itda_deps,
            )
            cr_node_id = "itda_commercial_register"
        else:
            # LLC or One-Person Company via GAFI
            add_step(
                "itda_trade_name_clearance",
                "Obtain Trade Name Non-Confusion Certificate (شهادة عدم الالتباس)",
                "ITDA",
                "itda_trade_name_clearance_v1",
                "1 business day",
                "Short validity window — submit to GAFI promptly after issuance.",
            )
            gafi_deps = ["itda_trade_name_clearance"]
            if "real_estate_proof_of_date" in graph:
                gafi_deps.append("real_estate_proof_of_date")
            if "mechanized_poa_issuance" in graph:
                gafi_deps.append("mechanized_poa_issuance")
            if "foreign_security_inquiry" in graph:
                gafi_deps.append("foreign_security_inquiry")
            if "sector_prior_approval" in graph:
                gafi_deps.append("sector_prior_approval")

            if params.legal_form == "one_person_company":
                add_step(
                    "opc_bank_capital_deposit",
                    "Deposit Full Declared Capital & Obtain Bank Deposit Certificate",
                    "ACCREDITED_BANK",
                    "gafi_opc_v2",
                    "1-2 business days",
                    depends_on=["itda_trade_name_clearance"],
                )
                gafi_deps.append("opc_bank_capital_deposit")

            add_step(
                "gafi_incorporation_filing",
                (
                    "Incorporate One-Person Company via GAFI (Online or ISC) — Unified CR & Tax Issuance"
                    if params.legal_form == "one_person_company"
                    else "Incorporate LLC via GAFI (Online or ISC) — Unified CR & Tax Issuance"
                ),
                "GAFI",
                "gafi_opc_v2" if params.legal_form == "one_person_company" else "gafi_llc_v2",
                "2-5 business days",
                "GAFI coordinates integrated Commercial Register, Tax Card, and Social Insurance issuance.",
                depends_on=gafi_deps,
            )
            cr_node_id = "gafi_incorporation_filing"
            tax_node_id = "gafi_incorporation_filing"

        # Post-registration steps
        add_step(
            "eta_einvoicing_setup",
            "Enroll in ETA e-Invoicing / e-Receipt Portal with Digital Signature Token",
            "ETA",
            "eta_einvoicing_ereceipt_v2",
            "2-5 business days",
            "Mandatory for B2B commercial entities and Law 6/2025 SME tax incentives.",
            depends_on=[tax_node_id],
        )

        if params.estimated_annual_turnover_egp >= 500_000 or params.is_importer_or_exporter:
            add_step(
                "eta_vat_registration",
                "Register for Value-Added Tax (VAT) under Law 67/2016",
                "ETA",
                "eta_vat_threshold_v2",
                "1-3 business days",
                "Mandatory within 30 days of reaching EGP 500,000 turnover (or immediately for importers/exporters).",
                depends_on=[tax_node_id, cr_node_id],
            )

        if params.estimated_annual_turnover_egp <= 20_000_000:
            add_step(
                "eta_law_6_2025_election",
                "Evaluate & Elect Law No. 6 of 2025 Simplified Tax Regime (0.4%-1.5% turnover tax)",
                "ETA",
                "eta_law_6_2025_simplified_tax_v1",
                "1-3 business days",
                "Elective with 5-year binding commitment; enables quarterly VAT & 5-year audit deferral.",
                depends_on=["eta_einvoicing_setup"],
            )

        if params.estimated_annual_turnover_egp <= 200_000_000:
            add_step(
                "msmeda_classification",
                "Apply for MSMEDA Small Enterprise Classification Certificate (Law 152/2020)",
                "MSMEDA",
                "msmeda_law_152_2020_v2",
                "2-5 business days",
                "Unlocks 2% machinery customs rate and MSME incentives.",
                depends_on=[cr_node_id, tax_node_id],
            )

        if params.has_physical_shop:
            add_step(
                "public_shop_license",
                "Obtain Public Shop Operating License / Notification (Law 154/2019)",
                "LOCAL_LICENSING_CENTER",
                "public_shops_law_154_2019_v2",
                "Varies by risk class & municipality",
                "Required before operating a physical commercial storefront.",
                depends_on=[cr_node_id, tax_node_id],
            )

        if params.has_employees:
            add_step(
                "nosi_social_insurance",
                "Open NOSI Employer Social Insurance File & Register Employees (Forms 1 & 2)",
                "NOSI",
                "nosi_social_insurance_v1",
                "2-4 business days",
                "Monthly contribution obligations & January Form 2 reconciliation.",
                depends_on=[cr_node_id, tax_node_id],
            )

        # Dynamic replanning: inject remediation nodes blocking the affected step
        replan_notes: list[str] = []
        for idx, ev in enumerate(params.replan_events, start=1):
            rem_id = f"remediate_{idx}_{ev.target_step_id}"
            target_exists = ev.target_step_id in graph
            graph.add_node(
                rem_id,
                title=f"[REPLAN REMEDIATION] {ev.remediation_action}",
                authority=(
                    graph.nodes[ev.target_step_id]["authority"]
                    if target_exists
                    else "APPLICANT_ACTION"
                ),
                source_doc_id="dynamic_replan",
                est_days="Immediate action required",
                deadline_note=f"Triggered by {ev.event_type}: {ev.reason}",
                is_remediation=True,
            )
            if target_exists:
                graph.add_edge(rem_id, ev.target_step_id)
            replan_notes.append(
                f"Injected remediation '{rem_id}' before '{ev.target_step_id}' due to {ev.event_type}: {ev.reason}"
            )

        if not nx.is_directed_acyclic_graph(graph):
            raise ValueError("Procedural graph contains a cycle; cannot plan valid roadmap.")

        order = list(nx.topological_sort(graph))
        completed_set = set(params.completed_steps)
        steps: list[dict[str, Any]] = []

        for seq, node_id in enumerate(order, start=1):
            attrs = graph.nodes[node_id]
            deps = list(graph.predecessors(node_id))
            unmet_deps = [d for d in deps if d not in completed_set]

            if node_id in completed_set:
                status = "COMPLETED"
            elif not unmet_deps:
                status = "READY"
            else:
                status = "BLOCKED"

            steps.append(
                {
                    "sequence": seq,
                    "step_id": node_id,
                    "title": attrs["title"],
                    "authority": attrs["authority"],
                    "source_doc_id": attrs["source_doc_id"],
                    "estimated_duration": attrs["est_days"],
                    "deadline_note": attrs.get("deadline_note", ""),
                    "depends_on": deps,
                    "unmet_dependencies": unmet_deps,
                    "status": status,
                    "is_remediation": bool(attrs.get("is_remediation", False)),
                }
            )

        critical_path = nx.dag_longest_path(graph) if len(graph) else []
        return {
            "legal_form": params.legal_form,
            "total_steps": len(steps),
            "completed_count": sum(1 for s in steps if s["status"] == "COMPLETED"),
            "ready_steps": [s["step_id"] for s in steps if s["status"] == "READY"],
            "blocked_steps": [s["step_id"] for s in steps if s["status"] == "BLOCKED"],
            "critical_path": critical_path,
            "replan_applied": len(replan_notes) > 0,
            "replan_notes": replan_notes,
            "steps": steps,
        }
