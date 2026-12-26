"""Lowkey conversational layer over the 5-agent Egyptian Paperwork Navigator."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select

from egypt_navigator.agents.compliance_agent import scan_text_for_injection
from egypt_navigator.agents.orchestrator import (
    EGYPT_GOVERNORATES,
    MainOrchestratorAgent,
    parse_objective_to_profile,
)
from egypt_navigator.db.models import BusinessCase
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.observability import SECURITY_EVENTS_TOTAL, log_structured, traced_span

STEP_COMPLETION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "real_estate_proof_of_date": ("proof of date", "إثبات تاريخ", "stamped the lease", "lease stamped", "shahr el-aqary", "shahr el aqary"),
    "eta_tax_card": ("tax card", "tax file", "البطاقة الضريبية", "got my tax"),
    "chamber_of_commerce_cert": ("chamber of commerce", "certificate of practice", "الغرفة التجارية"),
    "itda_commercial_register": ("commercial register", "commercial registry", "السجل التجاري"),
    "itda_trade_name_clearance": ("trade name", "non-confusion", "عدم الالتباس"),
    "opc_bank_capital_deposit": ("bank deposit", "deposited capital", "bank certificate"),
    "gafi_incorporation_filing": ("gafi incorporation", "incorporated at gafi", "finished gafi"),
    "eta_einvoicing_setup": ("e-invoicing", "einvoicing", "e-receipt", "digital token"),
    "eta_vat_registration": ("vat registration", "registered for vat"),
    "public_shop_license": ("shop license", "public shop", "law 154"),
    "nosi_social_insurance": ("social insurance", "nosi"),
    "sector_prior_approval": ("sector approval", "nfsa", "health approval", "food safety approval"),
}

QA_STARTERS = (
    "what is", "what's", "what are", "how do i", "how to", "do i need",
    "can i", "where do i", "when do i", "why ", "explain ", "tell me about",
    "is law ", "how long", "how much", "what papers", "what documents",
)

GENERIC_TITLE_PATTERNS = re.compile(
    r"^(?:sole proprietorship|one person company|llc)\s+in\s+[a-z\s]+$",
    re.I,
)


def _extract_project_or_industry(message: str) -> str | None:
    """Extract an explicit project/brand name or industry label for naming the case."""
    text = message.strip()
    patterns = (
        re.compile(
            r"(?:called|named|name is|project name is|brand name is|business name is|my project is|project:)\s+[\"']?([A-Za-z0-9\u0600-\u06FF &'\-]{2,50})[\"']?",
            re.I,
        ),
        re.compile(
            r"(?:industry is|sector is|industry:)\s+[\"']?([A-Za-z0-9\u0600-\u06FF &'\-]{2,50})[\"']?",
            re.I,
        ),
    )
    for pat in patterns:
        m = pat.search(text)
        if m:
            candidate = m.group(1).strip(" .,!?;:")
            if candidate:
                return candidate
    return None


def _build_case_title(
    project_or_industry: str | None,
    profile: dict[str, Any],
) -> str | None:
    if not project_or_industry:
        return None
    gov = profile.get("governorate", "Cairo")
    return f"{project_or_industry} ({gov})"

def _extract_incremental_overrides(
    message: str, existing: dict[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    """Extract only fields explicitly mentioned in a follow-up message and merge cleanly."""
    text = message.lower()
    updated = dict(existing)
    changed: list[str] = []

    def set_if(key: str, val: Any) -> None:
        if updated.get(key) != val:
            updated[key] = val
            changed.append(key)

    # Legal form
    if any(k in text for k in ("llc", "limited liability", "partners", "co-founder", "شركة ذات مسئولية")):
        set_if("legal_form", "llc")
    elif any(k in text for k in ("one-person", "one person", "opc", "شركة الشخص الواحد")):
        set_if("legal_form", "one_person_company")
    elif any(k in text for k in ("sole proprietorship", "just me", "solo", "by myself", "individual", "منشأة فردية")):
        if "one-person" not in text and "opc" not in text:
            set_if("legal_form", "sole_proprietorship")

    # Activity / sector
    if any(k in text for k in ("restaurant", "cafe", "coffee", "bakery", "food", "مطعم", "كافيه")):
        set_if("activity_type", "restaurant_cafe")
        set_if("has_physical_shop", True)
    elif any(k in text for k in ("pharmacy", "clinic", "medical", "صيدلية", "عيادة")):
        set_if("activity_type", "pharmacy_medical")
        set_if("has_physical_shop", True)
    elif any(k in text for k in ("factory", "manufacturing", "industrial", "مصنع")):
        set_if("activity_type", "industrial_manufacturing")
        set_if("has_physical_shop", True)
    elif any(k in text for k in ("tourism", "travel agency", "hotel", "سياحة")):
        set_if("activity_type", "tourism_hospitality")

    # Physical shop vs online/home
    has_online = any(
        k in text
        for k in (
            "online", "from home", "home-based", "home based", "e-commerce",
            "ecommerce", "no shop", "no physical", "instagram", "remote", "أونلاين", "من البيت",
        )
    )
    has_phys = any(
        k in text
        for k in ("physical shop", "storefront", "open a shop", "physical store", "restaurant", "cafe", "bakery", "pharmacy", "clinic", "factory", "محل", "مطعم")
    )
    if has_online and not has_phys:
        set_if("has_physical_shop", False)
    elif has_phys:
        set_if("has_physical_shop", True)

    # Turnover (supports "300k", "1.2m", "500,000", "2 million", etc.)
    m_k = re.search(r"(\d+(?:\.\d+)?)\s*k\b", text)
    m_mil = re.search(r"(\d+(?:\.\d+)?)\s*(?:million|m)\b", text)
    m_egp = re.search(r"(?:egp|le)\s*([\d,]+(?:\.\d+)?)|([\d,]{5,}(?:\.\d+)?)\s*(?:egp|le|pounds|a year|per year|annually)?", text)
    if m_mil:
        set_if("estimated_annual_turnover_egp", float(m_mil.group(1)) * 1_000_000.0)
    elif m_k:
        set_if("estimated_annual_turnover_egp", float(m_k.group(1)) * 1_000.0)
    elif m_egp:
        raw = (m_egp.group(1) or m_egp.group(2) or "").replace(",", "")
        if raw:
            try:
                val = float(raw)
                if val >= 10_000:
                    set_if("estimated_annual_turnover_egp", val)
            except ValueError:
                pass

    # Employees
    if any(k in text for k in ("no employee", "no staff", "no workers", "just myself", "zero employees")):
        set_if("has_employees", False)
    elif any(k in text for k in ("employee", "staff", "hire", "hiring", "workers", "موظفين")):
        set_if("has_employees", True)

    # Foreign / PoA / Import-Export
    if any(k in text for k in ("foreign", "non-egyptian", "expat", "passport", "أجنبي")):
        set_if("has_foreign_founders", True)
    if any(k in text for k in ("power of attorney", "poa", "lawyer", "accountant", "agent", "توكيل")):
        set_if("uses_agent_poa", True)
    if any(k in text for k in ("agent is also a partner", "partner acting as agent", "co-founder with poa")):
        set_if("agent_is_also_partner", True)
    if any(k in text for k in ("import", "export", "استيراد", "تصدير")):
        set_if("is_importer_or_exporter", True)
    if any(k in text for k in ("single client", "90% from one client", "only one client")):
        set_if("single_client_consulting_90pct", True)
    if "141" in text and "2004" in text:
        set_if("mentions_legacy_law_141", True)

    for gov in EGYPT_GOVERNORATES:
        if gov.lower() in text:
            set_if("governorate", gov)
            break

    if any(k in text for k in ("submit", "file my application", "send to portal", "apply now")):
        set_if("wants_simulated_submission", True)
        if updated.get("legal_form") in {"llc", "one_person_company"}:
            set_if("target_submission_authority", "GAFI")
        elif "itda" in text or "commercial register" in text:
            set_if("target_submission_authority", "ITDA")
        else:
            set_if("target_submission_authority", "ETA")
    else:
        updated["wants_simulated_submission"] = False

    return updated, changed


class ConversationalNavigator:
    """Friendly, lowkey multi-turn conversational interface backed by all 5 agents & PostgreSQL."""

    def __init__(self, db: DatabaseManager, orchestrator: MainOrchestratorAgent | None = None) -> None:
        self.db = db
        self.orchestrator = orchestrator or MainOrchestratorAgent(db=db)
        self.tools = self.orchestrator.tools.for_agent("ConversationalNavigator")
        self.memory = self.orchestrator.memory

    def _load_case(self, user_id: str, case_id: str | None) -> BusinessCase | None:
        if not case_id:
            return None
        with self.db.session() as session:
            return session.execute(
                select(BusinessCase).where(
                    BusinessCase.case_id == case_id,
                    BusinessCase.user_id == user_id,
                )
            ).scalar_one_or_none()

    def _detect_completed_step_intent(self, message: str) -> str | None:
        text = message.lower()
        completion_verbs = ("done with", "finished", "completed", "i got", "already got", "already have", "obtained", "i did")
        if not any(v in text for v in completion_verbs):
            return None
        for step_id, keywords in STEP_COMPLETION_KEYWORDS.items():
            if any(kw in text for kw in keywords):
                return step_id
        return None

    def _is_targeted_qa(self, message: str, has_active_case: bool, has_files: bool) -> bool:
        if has_files:
            return False
        text = message.strip().lower()
        # Treat explicit questions as research requests before checking workflow verbs.
        if text.endswith("?") or any(text.startswith(s) for s in QA_STARTERS):
            return True
        if any(k in text for k in ("submit", "file my application", "open a ", "open an ", "start a ", "start an ", "establish a ", "want to open")):
            return False
        if has_active_case and any(k in text for k in ("law 6", "law 154", "law 152", "law 141", "vat", "tax card", "gafi", "itda", "msmeda", "nosi", "proof of date")):
            return len(text.split()) <= 18
        return False

    def chat(
        self,
        user_id: str,
        message: str,
        case_id: str | None = None,
        uploaded_files: list[dict[str, str]] | None = None,
        autonomy_mode: str = "plan_with_approval",
    ) -> dict[str, Any]:
        """Process one conversational turn naturally while running the underlying agents."""
        if autonomy_mode not in {"advice_only", "plan_with_approval"}:
            raise ValueError("autonomy_mode must be 'advice_only' or 'plan_with_approval'")
        self.memory.ensure_user(user_id=user_id)
        text = message.strip()
        lower = text.lower()
        files = uploaded_files or []
        existing_case = self._load_case(user_id, case_id)

        # 0. Immediate prompt-injection guard even in casual chat
        inj_hits = scan_text_for_injection(text)
        if inj_hits and not files and existing_case is None:
            SECURITY_EVENTS_TOTAL.labels(event_type="prompt_injection", severity="high").inc()
            log_structured(
                component="ConversationalNavigator",
                event="SECURITY_ALERT",
                level="WARNING",
                rule_count=len(inj_hits),
            )
            return {
                "reply": (
                    "Hey — I noticed instructions trying to bypass compliance or skip human approval. "
                    "I can't override legal verification rules or submit anything without proper checks, "
                    "but I'm happy to walk you through the real Egyptian requirements step by step if you tell me what business you're starting."
                ),
                "mode": "security_guard",
                "case_id": case_id,
                "run_result": None,
                "follow_up_suggestions": [
                    "I want to open an online store from home",
                    "I want to open a small restaurant in Cairo",
                    "What documents do I need for a Tax Card?",
                ],
            }

        # 1. Simple greeting with no business intent yet
        if lower in {"hi", "hello", "hey", "salam", "salam alaikum", "ازيك", "اهلا", "مرحبا"} and not files:
            return {
                "reply": (
                    "Hey! I'm your Egyptian paperwork navigator. Tell me casually what kind of business "
                    "you're thinking of starting — like an online shop from home, a cafe/restaurant, or an LLC with partners — "
                    "and I'll break down the exact steps, papers, and tax rules for you.\n\n"
                    "*(Just a heads-up: I guide you using verified official sources and can simulate portal checks, "
                    "but I don't submit live applications to government portals.)*"
                ),
                "mode": "greeting",
                "case_id": case_id,
                "run_result": None,
                "follow_up_suggestions": [
                    "I want to open an online business from home",
                    "I want to open a small restaurant",
                    "I want to start an LLC with a partner",
                ],
            }

        # Read-only advice mode must not update a case, mark a step complete, or inspect uploads.
        if autonomy_mode == "advice_only":
            if files:
                return {
                    "reply": "Advice-only mode doesn't inspect or save uploaded documents. Switch to **Build/update my roadmap** to check a document.",
                    "mode": "advice_only_blocked",
                    "case_id": case_id,
                    "run_result": None,
                    "follow_up_suggestions": ["What documents do I need for an ETA Tax Card?"],
                }
            if self._detect_completed_step_intent(text) or not self._is_targeted_qa(
                text, has_active_case=existing_case is not None, has_files=False
            ):
                return {
                    "reply": "Advice-only mode answers questions without creating or changing a case. Switch to **Build/update my roadmap** if you'd like me to create or update your plan.",
                    "mode": "advice_only_blocked",
                    "case_id": case_id,
                    "run_result": None,
                    "follow_up_suggestions": ["What steps are needed to open a small business in Egypt?"],
                }

        # 2. User reports finishing a procedural step in natural language
        completed_step = self._detect_completed_step_intent(text)
        if completed_step and existing_case is not None:
            self.tools.call(
                "user_case_database",
                {
                    "action": "mark_step_completed",
                    "user_id": user_id,
                    "case_id": existing_case.case_id,
                    "step_id": completed_step,
                },
            )
            self.memory.write(
                user_id=user_id,
                case_id=existing_case.case_id,
                category="completed_step",
                content=f"User completed '{completed_step}' via chat.",
                structured_data={"step_id": completed_step},
                confidence=1.0,
            )
            run_out = self.orchestrator.run_case(
                user_id=user_id,
                objective=existing_case.objective,
                case_id=existing_case.case_id,
                profile_overrides={
                    "legal_form": existing_case.legal_form,
                    "activity_type": existing_case.activity_type,
                    "has_physical_shop": existing_case.has_physical_shop,
                    "estimated_annual_turnover_egp": existing_case.estimated_annual_turnover_egp,
                    "has_foreign_founders": existing_case.has_foreign_founders,
                    "uses_agent_poa": existing_case.uses_agent_poa,
                    "has_employees": existing_case.has_employees,
                    "governorate": existing_case.governorate,
                },
            )
            ready = [
                s for s in run_out["roadmap"].get("steps", []) if s["status"] == "READY"
            ]
            next_lines = "\n".join(
                f"- **{s['title']}** ({s['authority']})" for s in ready[:3]
            )
            reply = (
                f"Nice work! I marked **`{completed_step}`** as completed in your case (`{existing_case.case_id}`).\n\n"
                + (
                    f"Here's what's unlocked and ready for you next:\n{next_lines}"
                    if next_lines
                    else "Looks like all tracked steps in your roadmap are complete!"
                )
            )
            return {
                "reply": reply,
                "mode": "step_completed",
                "case_id": existing_case.case_id,
                "run_result": run_out,
                "follow_up_suggestions": [
                    "Show me my remaining checklist",
                    "What documents do I need for the next step?",
                ],
            }

        # 3. Targeted Q&A (concise grounded answer via official_document_search)
        # 3. Targeted Q&A (concise grounded answer via official_document_search)
        if self._is_targeted_qa(text, has_active_case=existing_case is not None, has_files=bool(files)):
            is_steps_question = any(
                k in lower
                for k in (
                    "what steps",
                    "steps to open",
                    "steps needed",
                    "roadmap",
                    "procedure to open",
                    "how to open",
                    "how do i open",
                )
            )
            search_res = self.tools.call(
                "official_document_search",
                {
                    "query": text,
                    "top_k": 5 if is_steps_question else 3,
                    "include_superseded": ("141" in lower or "outdated" in lower),
                },
            )
            results = search_res.data.get("results", []) if search_res.ok else []
            superseded = search_res.data.get("superseded_alerts", []) if search_res.ok else []

            if not search_res.ok:
                return {
                    "reply": "I couldn't reach the official-source search just now. Your case wasn't changed. Please try again in a moment; if it keeps failing, check the service status or ask an administrator.",
                    "mode": "qa_tool_error",
                    "case_id": case_id,
                    "run_result": {"tool_error": search_res.error.model_dump() if search_res.error else {"message": "Search failed"}},
                    "follow_up_suggestions": ["Try that question again"],
                }

            if not results:
                return {
                    "reply": (
                        "I couldn't verify an exact official Egyptian source for that specific question in my knowledge base, "
                        "so I won't guess. Could you tell me which authority or business type you're asking about (e.g., ETA Tax Card, GAFI LLC, ITDA Commercial Register, or Law 154/2019 shop license)?"
                    ),
                    "mode": "qa_unverified",
                    "case_id": case_id,
                    "run_result": None,
                    "follow_up_suggestions": [
                        "How do I get a Tax Card from ETA?",
                        "What is Law 6 of 2025 simplified tax?",
                        "Do I need a shop license for an online business?",
                    ],
                }

            parts: list[str] = []
            if superseded:
                parts.append(
                    f"**Quick heads-up:** {superseded[0]['warning']} "
                    "Make sure you follow the newer law instead."
                )

            if is_steps_question:
                parts.append(
                    "Here are the main steps to open a small business in Egypt "
                    "(switch to **Roadmap & Filing Mode** for a tailored, dependency-ordered roadmap):"
                )
                step_lines = [
                    (
                        f"{idx}. **{item['title']}** *({item['authority']})* — "
                        f"{item['excerpt'][:220].rstrip()}... "
                        f"*(Source: {item['source_url']})*"
                    )
                    for idx, item in enumerate(results, start=1)
                ]
                parts.append("\n".join(step_lines))
                parts.append(
                    "**Typical order:** Lease Proof of Date → Tax Card → Chamber of Commerce Certificate "
                    "→ Commercial Register → e-Invoicing / Shop License (if applicable)."
                )
            else:
                top = results[0]
                parts.append(f"**{top['title']}** *({top['authority']})*\n\n{top['excerpt']}")
                if top.get("deadlines_and_renewals"):
                    parts.append(
                        "**Deadlines / Renewals:** " + " ".join(top["deadlines_and_renewals"])
                    )
                if top.get("uncertainty_notes"):
                    parts.append(
                        f"**Good to verify locally:** {top['uncertainty_notes'][0]}"
                    )
                parts.append(
                    f"*Source:* {top['source_url']} (retrieved {top['retrieval_date']}, status: `{top['verification_status']}`)"
                )

            draft_reply = "\n\n".join(parts)
            llm_reply = self.orchestrator.llm.generate(
                system_prompt=(
                    "Answer the user's question in a warm, lowkey conversational tone using ONLY the verified facts below. "
                    "Keep it concise, preserve exact URLs/deadlines/disclaimers, and never invent fees."
                ),
                user_prompt=text,
                context_sections=[("VERIFIED_SOURCE", draft_reply, 1)],
                fallback_text=draft_reply,
            ).text

            return {
                "reply": llm_reply,
                "mode": "qa",
                "case_id": case_id,
                "run_result": {"citations": results},
                "follow_up_suggestions": [
                    "Build a full roadmap for my business",
                    "What is the VAT threshold in Egypt?",
                    "Tell me about Law 6 of 2025 tax rates",
                ],
            }
        # 4. Full Multi-Agent Business Planning / Document Verification / Simulated Submission
        profile_overrides: dict[str, Any] | None = None
        combined_objective = text
        is_follow_up = False

        if existing_case is not None:
            is_follow_up = True
            base_profile = {
                "legal_form": existing_case.legal_form,
                "activity_type": existing_case.activity_type,
                "has_physical_shop": existing_case.has_physical_shop,
                "estimated_annual_turnover_egp": existing_case.estimated_annual_turnover_egp,
                "has_foreign_founders": existing_case.has_foreign_founders,
                "uses_agent_poa": existing_case.uses_agent_poa,
                "has_employees": existing_case.has_employees,
                "governorate": existing_case.governorate,
            }
            merged, changed = _extract_incremental_overrides(text, base_profile)
            profile_overrides = merged
            combined_objective = f"{existing_case.objective} | Update: {text}"
        else:
            # Check if the user gave only a super brief first message (e.g., "I want to open a restaurant")
            base_parsed = parse_objective_to_profile(text).model_dump()
            merged, _ = _extract_incremental_overrides(text, base_parsed)
            profile_overrides = merged

        extracted_label = _extract_project_or_industry(text)
        if (
            not extracted_label
            and existing_case is not None
            and GENERIC_TITLE_PATTERNS.match((existing_case.title or "").strip())
            and 1 <= len(text.split()) <= 5
            and len(text) <= 50
            and not files
        ):
            extracted_label = text.strip(" .,!?;:")
        new_case_title = _build_case_title(extracted_label, profile_overrides or {})

        run_out = self.orchestrator.run_case(
            user_id=user_id,
            objective=combined_objective,
            case_id=existing_case.case_id if existing_case else None,
            case_title=new_case_title,
            uploaded_files=files,
            profile_overrides=profile_overrides,
        )

        # Persist updated case attributes when follow-up changed them
        if existing_case is not None and profile_overrides is not None:
            with self.db.session() as session:
                c = session.get(BusinessCase, existing_case.case_id)
                if c is not None:
                    c.legal_form = run_out["profile"]["legal_form"]
                    c.activity_type = run_out["profile"]["activity_type"]
                    c.has_physical_shop = run_out["profile"]["has_physical_shop"]
                    c.estimated_annual_turnover_egp = run_out["profile"]["estimated_annual_turnover_egp"]
                    c.has_foreign_founders = run_out["profile"]["has_foreign_founders"]
                    c.uses_agent_poa = run_out["profile"]["uses_agent_poa"]
                    c.has_employees = run_out["profile"]["has_employees"]
                    c.governorate = run_out["profile"]["governorate"]
                    c.objective = combined_objective
                    if new_case_title:
                        c.title = new_case_title

        current_title = new_case_title or (existing_case.title if existing_case else None)
        reply, suggestions = self._format_conversational_reply(
            user_message=text,
            run_out=run_out,
            is_follow_up=is_follow_up,
            has_files=bool(files),
            case_title=current_title,
        )
        return {
            "reply": reply,
            "mode": "workflow",
            "case_id": run_out["case_id"],
            "run_result": run_out,
            "follow_up_suggestions": suggestions,
        }

    def _format_conversational_reply(
        self,
        user_message: str,
        run_out: dict[str, Any],
        is_follow_up: bool,
        has_files: bool,
        case_title: str | None = None,
    ) -> tuple[str, list[str]]:
        p = run_out["profile"]
        comp = run_out["compliance_report"]
        ver = run_out["verification_report"]
        steps = run_out["roadmap"].get("steps", [])
        text_lower = user_message.lower()

        lines: list[str] = []

        # Security alert comes first if triggered
        if comp.get("quarantined_documents") or comp.get("security_alerts"):
            lines.append(
                "**Hold on — security flag:** My Compliance Agent detected suspicious override instructions "
                f"and quarantined {comp.get('quarantined_documents') or 'the flagged input'}. "
                "I'm ignoring those hidden instructions and keeping human review mandatory."
            )

        # Document verification feedback if files were attached
        if has_files:
            n_docs = ver.get("documents_processed", 0)
            incons = ver.get("cross_document_inconsistencies", [])
            missing_docs = ver.get("missing_documents", [])
            per_doc = ver.get("per_document_checks", [])
            lines.append(f"I just checked **{n_docs} uploaded document(s)** for completeness and consistency:")
            for chk in per_doc:
                if chk["complete"]:
                    lines.append(f"- `{chk['filename']}` ({chk['doc_type']}): looks complete.")
                else:
                    issues = ", ".join(chk["missing_fields"] + chk["warnings"])
                    lines.append(f"- `{chk['filename']}` ({chk['doc_type']}): **needs attention** — {issues}")
            for inc in incons:
                lines.append(f"- **Mismatch found:** {inc}")
            if missing_docs:
                lines.append(f"- **Still missing for your setup:** {', '.join(missing_docs)}")
            lines.append(
                "*(Reminder: automated checks only verify fields & consistency — never legal authenticity.)*"
            )
        else:
            # Friendly summary of the setup
            form_label = p["legal_form"].replace("_", " ")
            shop_str = "with a physical storefront" if p["has_physical_shop"] else "online / without a physical storefront"
            opener = (
                f"Got it — I updated your plan for a **{form_label}** ({shop_str}) in **{p['governorate']}**."
                if is_follow_up
                else f"Sure thing! Here's the straightforward plan for setting up a **{form_label}** ({shop_str}) in **{p['governorate']}**:"
            )
            lines.append(opener)

        # Outdated law warning if triggered
        for sa in run_out.get("research_findings", {}).get("superseded_alerts", []):
            lines.append(f"\n> **Heads-up:** {sa['warning']}")

        # Law 6/2025 consulting exclusion if triggered
        for viol in comp.get("compliance_violations", []):
            if "6 of 2025" in viol:
                lines.append(f"\n> **Tax note:** {viol}")

        # Reassure what they do NOT need (super helpful for online businesses!)
        skipped: list[str] = []
        if not p["has_physical_shop"]:
            skipped.append("no Law 154/2019 physical shop license")
        if p["estimated_annual_turnover_egp"] < 500_000 and not p["is_importer_or_exporter"]:
            skipped.append("no mandatory VAT registration yet (under EGP 500k)")
        if not p["has_employees"]:
            skipped.append("no NOSI employee file until you hire staff")
        if skipped and not has_files:
            lines.append(f"\n**Good news:** Based on what you shared, you have **{', '.join(skipped)}**.")

        # Concise sequenced steps (clean, readable, not overwhelming)
        if steps:
            lines.append("\n**Your steps in order:**")
            for s in steps:
                icon = "✅" if s["status"] == "COMPLETED" else ("🟢" if s["status"] == "READY" else "⏳")
                prefix = "⚠️ **[Fix First]** " if s.get("is_remediation") else ""
                lines.append(f"{s['sequence']}. {icon} {prefix}**{s['title']}** *({s['authority']})*")

        # Human approval prompt right inside chat if paused
        if run_out["status"] == "AWAITING_APPROVAL":
            lines.append(
                f"\n**Waiting for your go-ahead (`{run_out['approval_request_id']}`):** "
                "I paused before proceeding so you can review and click **Approve** or **Reject** below. "
                "*(Any portal filing here is `[SIMULATED]` — not an official government submission.)*"
            )

        # Smart, lowkey clarifying questions if key details weren't mentioned yet
        ask_qs: list[str] = []
        needs_case_name = not case_title or bool(GENERIC_TITLE_PATTERNS.match(case_title.strip()))
        if needs_case_name and not has_files:
            ask_qs.append(
                "What's your **project name** or **industry** (e.g., *called Nile Coffee* or *industry is Fintech*)? "
                "I'll name your case after it so you can easily find and reopen it anytime."
            )
        if not is_follow_up and not has_files:
            if not any(w in text_lower for w in ("partner", "llc", "opc", "one-person", "sole", "solo", "just me")):
                ask_qs.append("Are you starting **solo** or with **partners**?")
            if not re.search(r"(\d+\s*(k|m|million|egp|le))|\d{3},\d{3}", text_lower):
                ask_qs.append("Roughly what **annual revenue** do you expect (above or below **500k EGP** for VAT)?")
            if not any(w in text_lower for w in ("employee", "staff", "hire", "workers", "no staff", "no employee")):
                ask_qs.append("Will you have **employees** right away?")

        if ask_qs:
            lines.append(
                "\nIf you want me to tailor this even tighter, just reply casually:\n"
                + "\n".join(f"- {q}" for q in ask_qs)
            )
        elif not has_files and run_out["status"] == "COMPLETED":
            lines.append(
                "\nYou can ask me about any single step (like *\"how do I get the Tax Card?\"*), "
                "tell me when you finish a step (*\"I got the lease proof of date\"*), or attach a PDF/image for me to check."
            )

        draft = "\n".join(lines)
        final_text = self.orchestrator.llm.generate(
            system_prompt=(
                "You are a friendly, lowkey Egyptian small-business paperwork assistant. "
                "Rewrite or keep this response warm and concise, preserving every factual step, "
                "legal disclaimer, and [SIMULATED] notice without inventing fees or laws."
            ),
            user_prompt=user_message,
            context_sections=[("VERIFIED_AGENT_REPLY", draft, 1)],
            fallback_text=draft,
        ).text

        suggestions = [
            "How do I get the Proof of Date stamp?",
            "What papers do I need for the Tax Card?",
            "Tell me about Law 6 of 2025 simplified tax",
        ]
        if p["has_physical_shop"]:
            suggestions[0] = "What does the Law 154/2019 shop license require?"
        if steps and steps[0]["status"] == "READY":
            suggestions.append(f"I finished {steps[0]['step_id'].replace('_', ' ')}")

        return final_text, suggestions
