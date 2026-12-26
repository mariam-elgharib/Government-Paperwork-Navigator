"""Tool 5: Personalized Egyptian business application checklist generator."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from egypt_navigator.tools.base import BaseTool

REGULATED_SECTORS = {
    "food_and_beverage": ("NFSA / Municipal Health", "Food safety & health prior approval"),
    "restaurant_cafe": ("NFSA / Municipal Health", "Food safety, civil defense & public shop approval"),
    "pharmacy_medical": ("Ministry of Health / EDA", "Medical/pharmacy establishment prior license"),
    "industrial_manufacturing": ("IDA", "Industrial Development Authority prior approval & license"),
    "tourism_hospitality": ("Ministry of Tourism", "Tourism/hospitality prior approval"),
}


class ChecklistGeneratorInput(BaseModel):
    legal_form: str = Field(..., pattern="^(sole_proprietorship|one_person_company|llc)$")
    activity_type: str = Field(default="general_commercial")
    has_physical_shop: bool = True
    estimated_annual_turnover_egp: float = Field(default=400000.0, ge=0.0)
    has_foreign_founders: bool = False
    uses_agent_poa: bool = False
    agent_is_also_partner: bool = False
    has_employees: bool = False
    is_importer_or_exporter: bool = False
    governorate: str = "Cairo"


class ApplicationChecklistGeneratorTool(BaseTool[ChecklistGeneratorInput]):
    name = "application_checklist_generator"
    description = (
        "Builds a personalized, source-attributed document and compliance checklist "
        "for establishing a small business in Egypt, including tax/VAT/MSMEDA/shop rules."
    )
    input_model = ChecklistGeneratorInput

    def _run(self, params: ChecklistGeneratorInput) -> dict[str, Any]:
        items: list[dict[str, Any]] = []

        def add_item(
            code: str,
            title: str,
            authority: str,
            required: bool,
            source_doc_id: str,
            notes: str,
        ) -> None:
            items.append(
                {
                    "code": code,
                    "title": title,
                    "authority": authority,
                    "required": required,
                    "source_doc_id": source_doc_id,
                    "notes": notes,
                }
            )

        # Core identity
        if params.has_foreign_founders:
            add_item(
                "passport_copy",
                "Valid Passport Copy (+ Residency Permit if agent) + Original for inspection",
                "GAFI / ETA / ITDA",
                True,
                "gafi_sole_proprietorship_v2",
                "Required for all foreign founders/owners.",
            )
            add_item(
                "foreign_security_inquiry",
                "Foreign Founder Security Inquiry Form (استعلام أمني) + digital copy on CD (for LLC)",
                "GAFI",
                True,
                "gafi_llc_v2",
                "Mandatory security clearance form for foreign founders/managers.",
            )
        else:
            add_item(
                "national_id",
                "Valid Egyptian National ID (clear copy + original for inspection)",
                "GAFI / ETA / ITDA",
                True,
                "eta_tax_card_v2",
                "Ensure National ID is unexpired and name matches lease contract.",
            )

        # Premises & Real Estate Publicity
        if params.has_physical_shop or params.legal_form == "sole_proprietorship":
            add_item(
                "lease_proof_of_date",
                "Lease Agreement or Ownership Deed with Real Estate Publicity 'Proof of Date' (إثبات تاريخ)",
                "MOJ_REAL_ESTATE_PUBLICITY",
                True,
                "real_estate_publicity_proof_of_date_v1",
                "Must be stamped at الشهر العقاري BEFORE visiting ETA or ITDA.",
            )
            add_item(
                "recent_utility_bill",
                "Recent Electricity/Water/Gas Bill (or prepaid electricity meter receipt)",
                "ETA / ITDA",
                True,
                "eta_tax_card_v2",
                "Address on utility bill must match lease contract.",
            )

        # Corporate forms (LLC / OPC)
        if params.legal_form in {"llc", "one_person_company"}:
            add_item(
                "trade_name_certificate",
                "Trade Name Non-Confusion Certificate (شهادة عدم الالتباس)",
                "ITDA / GAFI",
                True,
                "itda_trade_name_clearance_v1",
                "Must be issued before GAFI incorporation filing.",
            )
            add_item(
                "auditor_certificate",
                "Original Accountants & Auditors Register Extract addressed to GAFI",
                "GAFI",
                True,
                "gafi_llc_v2",
                "Confirms appointed statutory auditor is licensed for corporate accounts.",
            )
            add_item(
                "legal_counsel_bar_card",
                "Legal Advisor Details (Appeals Court grade) + Valid Bar Association Card copy",
                "GAFI",
                True,
                "gafi_llc_v2",
                "Required to authenticate incorporation contract.",
            )

        if params.legal_form == "one_person_company":
            add_item(
                "bank_deposit_certificate",
                "Bank Capital Deposit Certificate proving full capital payment in an accredited bank",
                "GAFI",
                True,
                "gafi_opc_v2",
                "Verify current minimum OPC capital requirement directly with GAFI before deposit.",
            )

        if params.uses_agent_poa:
            clause_note = "Must explicitly authorize establishing companies/entities."
            if params.legal_form == "llc" and params.agent_is_also_partner:
                clause_note += (
                    " CRITICAL: Because agent is also a partner, PoA MUST include "
                    "'contracting with oneself and others' (التعاقد مع النفس والغير)."
                )
            add_item(
                "mechanized_poa",
                "Official Mechanized Power of Attorney (توكيل رسمي مميكن)",
                "MOJ_REAL_ESTATE_PUBLICITY",
                True,
                "gafi_llc_v2" if params.legal_form == "llc" else "gafi_sole_proprietorship_v2",
                clause_note,
            )

        # Tax & VAT & E-Invoicing
        add_item(
            "eta_tax_form",
            "ETA Tax Registration Application Form (نموذج طلب فتح ملف ضريبي) — free at local tax office",
            "ETA",
            True,
            "eta_tax_card_v2",
            "File within 30 days of starting activity; expect 24-48h physical site inspection (معاينة).",
        )
        add_item(
            "eta_einvoicing_token",
            "ETA e-Invoicing / e-Receipt Portal Registration + Accredited Digital Signature Token",
            "ETA",
            True,
            "eta_einvoicing_ereceipt_v2",
            "Mandatory for B2B e-invoicing and required to qualify for Law 6/2025 SME tax incentives.",
        )

        vat_mandatory = (
            params.estimated_annual_turnover_egp >= 500_000 or params.is_importer_or_exporter
        )
        add_item(
            "eta_vat_registration",
            "Value-Added Tax (VAT) Registration (Law 67/2016)",
            "ETA",
            vat_mandatory,
            "eta_vat_threshold_v2",
            (
                "MANDATORY: Turnover >= EGP 500,000 or import/export activity (apply within 30 days)."
                if vat_mandatory
                else "OPTIONAL/VOLUNTARY: Below EGP 500,000 threshold; register within 30 days if crossed."
            ),
        )

        # Law 6 of 2025 Simplified Tax & Law 152/2020 MSMEDA
        if params.estimated_annual_turnover_egp <= 20_000_000:
            add_item(
                "law_6_2025_simplified_tax",
                "Elective Application for Law No. 6 of 2025 Simplified Tax Regime (0.4%-1.5% turnover tax)",
                "ETA",
                False,
                "eta_law_6_2025_simplified_tax_v1",
                "Eligible (turnover <= EGP 20M). Note: 5-year binding commitment; excludes 1-2 client consulting.",
            )

        if params.estimated_annual_turnover_egp <= 200_000_000:
            tier = (
                "Micro (<1M EGP)"
                if params.estimated_annual_turnover_egp < 1_000_000
                else (
                    "Small (1M-50M EGP)"
                    if params.estimated_annual_turnover_egp < 50_000_000
                    else "Medium (50M-200M EGP)"
                )
            )
            add_item(
                "msmeda_classification",
                f"MSMEDA Enterprise Classification Certificate — {tier} (Law 152/2020)",
                "MSMEDA",
                False,
                "msmeda_law_152_2020_v2",
                "Unlocks 2% machinery customs rate, fee exemptions, and credit guarantees.",
            )

        # Chamber of Commerce & Commercial Register
        if params.legal_form == "sole_proprietorship":
            add_item(
                "chamber_of_commerce_cert",
                f"Certificate of Practice from {params.governorate} Chamber of Commerce",
                "CHAMBER_OF_COMMERCE",
                True,
                "chamber_of_commerce_practice_v1",
                "Prerequisite for ITDA Sole Proprietorship Commercial Register; renew annually.",
            )

        # Physical shop license (Law 154/2019)
        if params.has_physical_shop:
            add_item(
                "public_shop_license",
                f"Public Shop Operating License / Notification (Law 154/2019) — {params.governorate} Licensing Center",
                "LOCAL_LICENSING_CENTER",
                True,
                "public_shops_law_154_2019_v2",
                "Requires building license (or approved structural safety report) & civil defense compliance.",
            )

        # Social insurance (NOSI)
        add_item(
            "nosi_social_insurance",
            "NOSI Social Insurance Establishment & Owner/Employee Registration (Law 148/2019)",
            "NOSI",
            True if params.has_employees else False,
            "nosi_social_insurance_v1",
            (
                "MANDATORY: You indicated employees; open establishment file & submit Forms 1/2."
                if params.has_employees
                else "Recommended/Required for owner social insurance enrollment; mandatory immediately upon first hire."
            ),
        )

        # Regulated sector prior approval
        if params.activity_type in REGULATED_SECTORS:
            reg_auth, reg_desc = REGULATED_SECTORS[params.activity_type]
            add_item(
                "sector_prior_approval",
                f"Prior Sector Approval ({reg_auth}): {reg_desc}",
                reg_auth,
                True,
                "sector_prior_approvals_v1",
                "Verify exact local technical requirements directly with the sector regulator.",
            )

        return {
            "legal_form": params.legal_form,
            "governorate": params.governorate,
            "total_items": len(items),
            "mandatory_count": sum(1 for i in items if i["required"]),
            "optional_or_incentive_count": sum(1 for i in items if not i["required"]),
            "items": items,
            "unverified_fee_notice": (
                "Exact government stamp, notarization, Chamber of Commerce, and municipal "
                "licensing fees vary by capital, shop area, and governorate; verify current "
                "fee tariffs directly at the competent office before paying."
            ),
        }
