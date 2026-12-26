"""Streamlit Interactive Dashboard for the Egyptian Government Paperwork Navigator."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from egypt_navigator.agents.conversation import ConversationalNavigator
from egypt_navigator.agents.orchestrator import MainOrchestratorAgent
from egypt_navigator.config import get_settings
from egypt_navigator.db.models import (
    AgentMessageRecord,
    ApprovalRequest,
    ExecutionLog,
    NotificationRecord,
    PromptVersion,
    WorkflowRun,
)
from egypt_navigator.db.session import get_db_manager
from egypt_navigator.knowledge.retriever import HybridDocumentRetriever
from egypt_navigator.learning.reflexion import ReflexionLearningEngine
from egypt_navigator.memory.manager import MemoryManager
from egypt_navigator.tools.registry import ToolRegistry

st.set_page_config(
    page_title="Egyptian Government Paperwork Navigator",
    page_icon="🏛️",
    layout="wide",
)

st.markdown(
    """
    <style>
    /* Force primary buttons (including New Chat) to blue */
    button[kind="primary"] {
        background-color: #1f77b4 !important;
        border-color: #1f77b4 !important;
        color: white !important;
    }
    button[kind="primary"]:hover {
        background-color: #165a8a !important;
        border-color: #165a8a !important;
    }
    /* Badge for Roadmap & Filing Mode */
    .mode-card-badge {
        display: inline-block;
        background-color: #e6f2fa;
        color: #1f77b4;
        font-size: 0.72rem;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 999px;
        margin-left: 6px;
        vertical-align: middle;
        border: 1px solid #b6d8f0;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

@st.cache_resource
def init_services() -> tuple[Any, ToolRegistry, MemoryManager, MainOrchestratorAgent, ConversationalNavigator, ReflexionLearningEngine]:
    from prometheus_client import start_http_server
    from egypt_navigator.observability.telemetry import init_telemetry

    init_telemetry("egypt-paperwork-navigator")
    try:
        start_http_server(8502)
    except OSError:
        pass
    db = get_db_manager()
    db.create_tables()
    tools = ToolRegistry(db=db)
    memory = MemoryManager(db=db)
    orchestrator = MainOrchestratorAgent(db=db, tools=tools, memory=memory)
    conversational = ConversationalNavigator(db=db, orchestrator=orchestrator)
    learning = ReflexionLearningEngine(db=db)
    return db, tools, memory, orchestrator, conversational, learning


db, tools, memory, orchestrator, conversational, learning = init_services()
settings = get_settings()

# Sidebar — User Isolation & System Telemetry
st.sidebar.title("🏛️ Egypt Paperwork Navigator")
st.sidebar.caption("Multi-Agent Agentic AI • Small-Business Establishment")

user_id = st.sidebar.text_input("Active User ID (Per-User Isolation)", value="USER")
health = db.health_check()
st.sidebar.success(f"DB: {health['dialect'].upper()} Connected")
st.sidebar.info(f"LLM Mode: {orchestrator.llm.resolve_provider()}")
st.sidebar.info(f"Registered Typed Tools: {len(tools.list_tools())}")

with db.session() as s:
    active_pv = s.execute(
        select(PromptVersion).where(PromptVersion.is_active.is_(True)).order_by(PromptVersion.created_at.desc())
    ).scalars().first()
if active_pv:
    st.sidebar.success(f"Active Policy Version: {active_pv.version_tag}")
else:
    st.sidebar.warning("Policy Version: v1 (run Learning Eval tab to train v2)")

st.sidebar.divider()
st.sidebar.warning(
    "**Disclaimer:** This system does NOT submit live applications to Egyptian government "
    "authorities. All portal submissions are clearly marked `[SIMULATED]`, and automated "
    "document checks never certify legal authenticity."
)

# Main tabs
tabs = st.tabs(
    [
        "1. Chat Navigator",
        "2. Roadmap & Checklist",
        "3. Document Verification",
        "4. Human Approval Queue",
        "5. PostgreSQL Memory & Trace",
        "6. Retrieval & Learning Benchmarks",
    ]
)

# ---------------------------------------------------------------------------
# TAB 1: Lowkey Conversational Multi-Agent Navigator
# ---------------------------------------------------------------------------
with tabs[0]:
    col_head, col_reset = st.columns([5, 1])
    with col_head:
        st.subheader("💬 Egyptian Paperwork Navigator")
        st.caption(
            "Chat naturally about your business idea, upload a document to check, or ask about any Egyptian requirement."
        )
    with col_reset:
        if st.button("New Chat", key="new_chat_btn", type="primary", width="stretch"):
            st.session_state["chat_messages"] = []
            st.session_state["active_case_id"] = None
            st.session_state["chat_suggestions"] = [
                "I want to open an online business from home",
                "I want to open a small restaurant in Giza",
                "What documents do I need for an ETA Tax Card?",
                "Tell me about Law 6 of 2025 simplified tax",
            ]
            st.rerun()

    if "autonomy_mode" not in st.session_state:
        st.session_state["autonomy_mode"] = "plan_with_approval"

    st.markdown(
        "**How should the navigator act?**",
        help="Both modes are advisory. Roadmap & Filing Mode can build a case plan; simulated filings still require your explicit approval.",
    )

    m_col1, m_col2 = st.columns(2)
    is_advice = st.session_state["autonomy_mode"] == "advice_only"
    is_roadmap = not is_advice

    with m_col1:
        with st.container(border=True):
            dot = "🔵" if is_advice else "⚪"
            st.markdown(f"{dot} **ℹ️ Advice Mode**")
            st.caption("Answer questions only (don't create or change a case)")
            if st.button(
                "Selected" if is_advice else "Use Advice Mode",
                key="select_advice_mode",
                type="primary" if is_advice else "secondary",
                disabled=is_advice,
                width="stretch",
            ):
                st.session_state["autonomy_mode"] = "advice_only"
                st.rerun()

    with m_col2:
        with st.container(border=True):
            dot = "🔵" if is_roadmap else "⚪"
            st.markdown(
                f'{dot} **🗺️ Roadmap & Filing Mode** <span class="mode-card-badge">RECOMMENDED</span>',
                unsafe_allow_html=True,
            )
            st.caption("Build/update my roadmap (pause for approval before simulated filing)")
            if st.button(
                "Selected" if is_roadmap else "Use Roadmap Mode",
                key="select_roadmap_mode",
                type="primary" if is_roadmap else "secondary",
                disabled=is_roadmap,
                width="stretch",
            ):
                st.session_state["autonomy_mode"] = "plan_with_approval"
                st.rerun()

    autonomy_mode = st.session_state["autonomy_mode"]

    # Reset chat cleanly if user switches Active User ID (per-user isolation)
    if st.session_state.get("chat_owner") != user_id:
        st.session_state["chat_owner"] = user_id
        st.session_state["chat_messages"] = [
            {
                "role": "assistant",
                "content": (
                    "Hey! Tell me casually what kind of business you're planning to open in Egypt — "
                    "like an online store from home, a cafe/restaurant, or an LLC with partners — "
                    "and I'll walk you through the exact papers, steps, and tax rules.\n\n"
                    "*(Heads-up: I pull from verified official Egyptian sources and can simulate portal checks, "
                    "but I don't submit live applications to government websites.)*"
                ),
            }
        ]
        st.session_state["active_case_id"] = None
        st.session_state["chat_suggestions"] = [
            "I want to open an online business from home",
            "I want to open a small restaurant in Giza",
            "I want to form an LLC with 2 partners",
            "What is Law 6 of 2025?",
        ]

    syn_dir = settings.synthetic_dir
    syn_files = sorted(syn_dir.glob("*.*")) if syn_dir.exists() else []

    def infer_doc_type(fname: str) -> str:
        low = fname.lower()
        if "national_id" in low:
            return "national_id"
        if "lease" in low or "prompt_injection" in low:
            return "lease_agreement"
        if "utility" in low:
            return "utility_bill"
        if "poa" in low:
            return "power_of_attorney"
        if "trade_name" in low:
            return "trade_name_certificate"
        if "bank_deposit" in low:
            return "bank_deposit_certificate"
        return "unknown"

    # Optional subtle drawer for attaching documents or demoing checkpoint recovery
    with st.expander("📎 Attach a PDF/Image (or synthetic test doc) to your next message", expanded=False):
        c_att1, c_att2 = st.columns(2)
        with c_att1:
            chat_upload = st.file_uploader(
                "Upload your PDF/PNG/JPG",
                type=["pdf", "png", "jpg", "jpeg", "txt"],
                key="chat_file_upload",
            )
            chat_upload_type = st.selectbox(
                "Uploaded document type",
                [
                    "lease_agreement",
                    "national_id",
                    "utility_bill",
                    "power_of_attorney",
                    "trade_name_certificate",
                    "bank_deposit_certificate",
                    "passport",
                ],
                key="chat_doc_type",
            )
        with c_att2:
            selected_syn = st.multiselect(
                "Or attach clearly labeled [SYNTHETIC] test documents:",
                options=[f.name for f in syn_files],
                key="chat_syn_select",
            )

    # Render conversation history
    for idx, msg in enumerate(st.session_state["chat_messages"]):
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

            # Inline Approve / Reject buttons right inside chat if workflow paused for human approval
            run_data = msg.get("run_result")
            if msg["role"] == "assistant" and isinstance(run_data, dict):
                citations = run_data.get("citations", [])
                research = run_data.get("research_findings", {})
                top_score = citations[0].get("score") if citations else research.get("top_retrieval_score")
                uncertainties = run_data.get("uncertainties", []) or research.get("uncertainties", [])
                if top_score is not None or uncertainties:
                    with st.expander("Confidence and limits", expanded=bool(uncertainties)):
                        if top_score is not None:
                            st.caption(
                                f"Best source match score: {float(top_score):.3f}. This is a retrieval ranking score, not a probability that the answer is correct."
                            )
                        if uncertainties:
                            st.markdown("**Please verify these points:**")
                            for item in uncertainties[:6]:
                                st.write(f"- {item}")
            if (
                msg["role"] == "assistant"
                and isinstance(run_data, dict)
                and run_data.get("status") == "AWAITING_APPROVAL"
                and run_data.get("approval_request_id")
            ):
                apr_id = run_data["approval_request_id"]
                with db.session() as s:
                    apr_row = s.get(ApprovalRequest, apr_id)
                    apr_pending = apr_row is not None and apr_row.status == "PENDING"
                if apr_pending:
                    b1, b2 = st.columns(2)
                    if b1.button("✅ Approve & Continue", key=f"chat_apr_{idx}_{apr_id}", type="primary", width="stretch"):
                        resumed = orchestrator.decide_approval(apr_id, user_id, "APPROVED", "Approved in chat")
                        sim_list = resumed.get("simulated_submissions", [])
                        if sim_list:
                            sim = sim_list[-1]
                            note = (
                                f"**Approved (`{apr_id}`)** — `[SIMULATED]` {sim['authority']} portal returned "
                                f"**{sim['status']}** (`{sim['tracking_number']}`): {sim['authority_feedback']}"
                            )
                            if resumed.get("roadmap", {}).get("replan_notes"):
                                note += "\n\n**I automatically replanned your roadmap:**\n" + "\n".join(
                                    f"- {n}" for n in resumed["roadmap"]["replan_notes"]
                                )
                        else:
                            note = (
                                f"**Approved (`{apr_id}`)** — workflow finished (`{resumed['status']}`). "
                                + (" ".join(resumed.get("uncertainties", [])[:1]))
                            )
                        st.session_state["chat_messages"].append(
                            {"role": "assistant", "content": note, "run_result": resumed}
                        )
                        st.rerun()
                    if b2.button("❌ Reject", key=f"chat_rej_{idx}_{apr_id}", width="stretch"):
                        resumed = orchestrator.decide_approval(apr_id, user_id, "REJECTED", "Rejected in chat")
                        st.session_state["chat_messages"].append(
                            {
                                "role": "assistant",
                                "content": f"Got it — I rejected **`{apr_id}`** and didn't submit anything. Tell me how you'd like to adjust the plan.",
                                "run_result": resumed,
                            }
                        )
                        st.rerun()

            # Collapsible under-the-hood trace so chat stays clean & lowkey
            if msg["role"] == "assistant" and isinstance(run_data, dict):
                cites = run_data.get("citations", [])
                if cites or run_data.get("profile"):
                    with st.expander("Under the hood: sources & agent state", expanded=False):
                        if run_data.get("case_id"):
                            st.caption(
                                f"Case: `{run_data['case_id']}` | Run: `{run_data.get('run_id', 'qa')}` | "
                                f"Risk: `{run_data.get('compliance_report', {}).get('risk_level', 'N/A')}`"
                            )
                        for c in cites[:6]:
                            st.markdown(
                                f"- **{c.get('authority', '')}** `{c.get('doc_id', '')}` "
                                f"({c.get('verification_status', '')}) — {c.get('source_url', '')} "
                                f"*(retrieved {c.get('retrieval_date', '')})*"
                            )

    # Subtle clickable quick-reply chips
    suggestions = st.session_state.get("chat_suggestions", [])
    pending_chip: str | None = None
    if suggestions:
        chip_cols = st.columns(min(4, len(suggestions)))
        for i, sug in enumerate(suggestions[:4]):
            if chip_cols[i].button(sug, key=f"chip_{i}_{len(st.session_state['chat_messages'])}", width="stretch"):
                pending_chip = sug

    # Chat input bar
    typed_msg = st.chat_input("Ask anything — e.g. 'I want to open an online business from home' or 'What is Law 6 of 2025?'")
    user_turn = pending_chip or typed_msg

    if user_turn:
        if autonomy_mode == "advice_only":
            # Send only a marker so the navigator can explain the mode restriction; do not persist the file.
            attached = (
                [{"file_path": "[not saved in advice-only mode]", "doc_type": "unknown"}]
                if selected_syn or chat_upload is not None
                else []
            )
        else:
            attached = [
                {"file_path": str(syn_dir / fname), "doc_type": infer_doc_type(fname)}
                for fname in selected_syn
            ]
            if chat_upload is not None:
                try:
                    dest_dir = settings.uploads_dir / user_id / "chat"
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest_path = dest_dir / Path(chat_upload.name).name
                    dest_path.write_bytes(chat_upload.getvalue())
                except OSError:
                    logging.getLogger(__name__).exception("Chat upload could not be saved")
                    st.session_state["chat_messages"].append(
                        {"role": "assistant", "content": "I couldn't save that upload, so I didn't inspect it. Check the file and available storage, then try again."}
                    )
                    st.rerun()
                attached.append({"file_path": str(dest_path), "doc_type": chat_upload_type})

        display_turn = user_turn
        if attached:
            display_turn += "\n\n*Attached:* " + ", ".join(f"`{Path(a['file_path']).name}`" for a in attached)
        st.session_state["chat_messages"].append({"role": "user", "content": display_turn})

        with st.spinner("Thinking through Egyptian requirements..."):
            try:
                resp = conversational.chat(
                    user_id=user_id,
                    message=user_turn,
                    case_id=st.session_state.get("active_case_id"),
                    uploaded_files=attached,
                    autonomy_mode=autonomy_mode,
                )
            except Exception:
                logging.getLogger(__name__).exception("Chat turn failed")
                resp = {
                    "reply": (
                        "I couldn't finish that turn because a service or file operation failed. "
                        "Check your case list before retrying, in case part of the request was saved. "
                        "If it keeps happening, check the service status or ask an administrator."
                    ),
                    "mode": "request_error",
                    "case_id": st.session_state.get("active_case_id"),
                    "run_result": None,
                    "follow_up_suggestions": ["Try again"],
                }

        if resp.get("case_id"):
            st.session_state["active_case_id"] = resp["case_id"]
        if resp.get("follow_up_suggestions"):
            st.session_state["chat_suggestions"] = resp["follow_up_suggestions"]
        st.session_state["chat_messages"].append(
            {
                "role": "assistant",
                "content": resp["reply"],
                "run_result": resp.get("run_result"),
            }
        )
        st.rerun()

# ---------------------------------------------------------------------------
# TAB 2: Roadmap & Checklist
# ---------------------------------------------------------------------------
with tabs[1]:
    st.header("Personalized Procedural Roadmap & Progress Tracker")
    cases_res = tools.call("user_case_database", {"action": "list", "user_id": user_id})
    cases = cases_res.data.get("cases", []) if cases_res.ok else []
    if not cases:
        st.info("No cases found for this user yet. Start a business idea in **1. Chat Navigator** first.")
    else:
        case_map = {f"{c['case_id']} — {c['title']} ({c['status']})": c for c in cases}
        chosen_label = st.selectbox("Select Case / Project", list(case_map.keys()))
        case = case_map[chosen_label]
        roadmap = case.get("roadmap", {})
        steps = roadmap.get("steps", [])

        # Quick case metadata bar
        st.caption(
            f"**Legal Form:** `{case.get('legal_form', 'N/A').replace('_', ' ').title()}`  |  "
            f"**Governorate:** `{case.get('governorate', 'Cairo')}`  |  "
            f"**Activity:** `{case.get('activity_type', 'general_commercial').replace('_', ' ').title()}`  |  "
            f"**Status:** `{case.get('status', 'ACTIVE')}`"
        )

        if roadmap.get("replan_applied"):
            with st.container(border=True):
                st.warning("**Dynamic Replanning Applied:**")
                for note in roadmap.get("replan_notes", []):
                    st.write(f"- {note}")

        if steps:
            total = len(steps)
            completed_steps = [s for s in steps if s["status"] == "COMPLETED"]
            ready_steps = [s for s in steps if s["status"] == "READY"]
            blocked_steps = [s for s in steps if s["status"] not in {"COMPLETED", "READY"}]
            pct = int(round((len(completed_steps) / total) * 100)) if total else 0

            # 1. Top KPI strip + Progress bar
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Overall Progress", f"{pct}%")
            m2.metric("Completed", f"{len(completed_steps)} / {total}")
            m3.metric("Ready Now", len(ready_steps))
            m4.metric("Blocked", len(blocked_steps))
            st.progress(pct / 100)

            st.divider()

            def _complete_step(step_id: str) -> None:
                tools.call(
                    "user_case_database",
                    {
                        "action": "mark_step_completed",
                        "user_id": user_id,
                        "case_id": case["case_id"],
                        "step_id": step_id,
                    },
                )
                memory.write(
                    user_id=user_id,
                    case_id=case["case_id"],
                    category="completed_step",
                    content=f"Completed procedural step '{step_id}'.",
                    structured_data={"step_id": step_id},
                    confidence=1.0,
                )
                orchestrator.run_case(
                    user_id=user_id,
                    objective=case["objective"],
                    case_id=case["case_id"],
                )
                st.success(f"Marked '{step_id}' completed and unlocked dependent steps!")
                st.rerun()

            # 2. Actionable Step Cards (Ready -> Blocked -> Completed)
            st.subheader("🗺️ Interactive Workflow")

            if ready_steps:
                st.markdown("#### 🟢 Ready to Start Now")
                for s in ready_steps:
                    with st.container(border=True):
                        c_info, c_btn = st.columns([4, 1])
                        with c_info:
                            badge = "⚠️ **[Fix First]** " if s.get("is_remediation") else ""
                            st.markdown(f"**{s['sequence']}. {badge}{s['title']}**")
                            deps = ", ".join(s.get("depends_on", [])) or "None"
                            st.caption(
                                f"Authority: `{s['authority']}`  •  "
                                f"Dependencies: `{deps}`  •  "
                                f"Source: `{s['source_doc_id']}`"
                            )
                        with c_btn:
                            if st.button(
                                "✅ Mark Done",
                                key=f"done_{case['case_id']}_{s['step_id']}",
                                type="primary",
                                width="stretch",
                            ):
                                _complete_step(s["step_id"])

            if blocked_steps:
                st.markdown("#### ⏳ Upcoming (Waiting on Dependencies)")
                for s in blocked_steps:
                    with st.container(border=True):
                        st.markdown(f"**{s['sequence']}. {s['title']}**")
                        deps = ", ".join(s.get("depends_on", [])) or "None"
                        st.caption(
                            f"Authority: `{s['authority']}`  •  "
                            f"Waiting on: `{deps}`  •  "
                            f"Source: `{s['source_doc_id']}`"
                        )

            if completed_steps:
                with st.expander(f"✅ Completed Steps ({len(completed_steps)})", expanded=False):
                    for s in completed_steps:
                        st.markdown(
                            f"- ~~**{s['sequence']}. {s['title']}**~~ "
                            f"*({s['authority']} • `{s['source_doc_id']}`)*"
                        )

            # Keep raw table accessible for exports / demos
            with st.expander("📊 View Raw Roadmap Table", expanded=False):
                df_steps = pd.DataFrame(
                    [
                        {
                            "Seq": s["sequence"],
                            "Step ID": s["step_id"],
                            "Status": s["status"],
                            "Authority": s["authority"],
                            "Procedure": s["title"],
                            "Dependencies": ", ".join(s.get("depends_on", [])) or "None",
                            "Source": s["source_doc_id"],
                        }
                        for s in steps
                    ]
                )
                st.dataframe(df_steps, width="stretch", hide_index=True)

        # 3. Source-Cited Document Checklist
        st.divider()
        st.subheader("📋 Source-Cited Document Checklist")
        chk_items = case.get("checklist", {}).get("items", [])
        if chk_items:
            only_req = st.toggle("Show required documents only", value=False, key=f"req_{case['case_id']}")
            filtered_items = [i for i in chk_items if i.get("required")] if only_req else chk_items
            for item in filtered_items:
                with st.container(border=True):
                    req_tag = "🔴 Required" if item.get("required") else "⚪ Optional / Conditional"
                    st.markdown(f"**{item.get('title', item.get('code', 'Document'))}** — {req_tag}")
                    st.caption(
                        f"Authority: `{item.get('authority', 'N/A')}`  •  "
                        f"Source: `{item.get('source_doc_id', 'N/A')}`"
                    )
                    if item.get("notes"):
                        st.write(item["notes"])
            fee_notice = case.get("checklist", {}).get("unverified_fee_notice", "")
            if fee_notice:
                st.caption(fee_notice)

# ---------------------------------------------------------------------------
# TAB 3: Document Upload & Verification
# ---------------------------------------------------------------------------
with tabs[2]:
    st.header("Document Verification")
    st.caption(
        "Checks completeness, expiry dates, and consistency only — never claims legal authenticity."
    )

    c_up, c_type = st.columns([2, 1])
    with c_up:
        uploaded = st.file_uploader(
            "Upload PDF or Scanned Image",
            type=["pdf", "png", "jpg", "jpeg", "txt"],
            key="tab3_file_upload",
        )
    with c_type:
        up_doc_type = st.selectbox(
            "Document Type",
            [
                "national_id",
                "passport",
                "lease_agreement",
                "utility_bill",
                "power_of_attorney",
                "trade_name_certificate",
                "bank_deposit_certificate",
            ],
            key="tab3_doc_type",
        )

    if uploaded is not None and st.button("🔍 Inspect Document", type="primary"):
        dest_dir = settings.uploads_dir / user_id / "adhoc"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / Path(uploaded.name).name
        dest_path.write_bytes(uploaded.getvalue())

        tool_name = (
            "ocr_document_reader"
            if dest_path.suffix.lower() in {".png", ".jpg", ".jpeg"}
            else "pdf_document_extractor"
        )
        res = tools.call(tool_name, {"file_path": str(dest_path)})

        if not res.ok:
            err_msg = res.error.message if res.error else "Unknown extraction error."
            st.error(f"**Could not read document:** {err_msg}")
        else:
            data = res.data
            extracted = data.get("extracted_fields", {})
            issues = list(data.get("validation_issues", []))

            # Security / prompt-injection check
            from egypt_navigator.agents.compliance_agent import scan_text_for_injection

            inj = scan_text_for_injection(data.get("raw_text", ""))
            if inj:
                from egypt_navigator.observability.telemetry import (
                    SECURITY_EVENTS_TOTAL,
                    log_structured,
                )

                SECURITY_EVENTS_TOTAL.labels(
                    event_type="prompt_injection", severity="critical"
                ).inc()
                log_structured(
                    "StreamlitTab3", "PROMPT_INJECTION_DETECTED", level="ERROR", flags=inj
                )
                flags = ", ".join(
                    str(item.get("rule_id") or item.get("pattern") or item.get("match") or item)
                    if isinstance(item, dict)
                    else str(item)
                    for item in inj
                )
                issues.append(f"Prompt-injection text detected: {flags}")
    
            is_valid = (data.get("is_valid") is not False) and len(issues) == 0

            # 1. Clear top verdict banner
            if is_valid:
                st.success(f"**VALID** — `{data.get('filename', uploaded.name)}` passed automated checks.")
            else:
                st.error(
                    f"**INVALID** — `{data.get('filename', uploaded.name)}` failed validation:\n"
                    + "\n".join(f"- {issue}" for issue in issues)
                )

            # 2. Compact summary metrics
            m1, m2, m3 = st.columns(3)
            m1.metric("Status", "VALID" if is_valid else "INVALID")
            m2.metric("Pages", data.get("page_count", 0))
            m3.metric("Fields Found", len(extracted))

            # 3. Clean extracted-fields table
            if extracted:
                st.subheader("Extracted Fields")
                field_rows = [
                    {
                        "Field": k.replace("_", " ").title(),
                        "Value": "Yes" if v is True else ("No" if v is False else str(v)),
                    }
                    for k, v in extracted.items()
                ]
                st.dataframe(pd.DataFrame(field_rows), width="stretch", hide_index=True)

            # Optional raw JSON & tool details
            with st.expander("Raw extraction details (JSON)", expanded=False):
                st.caption(f"Tool: `{tool_name}`")
                st.json({k: v for k, v in data.items() if k != "raw_text"})

# ---------------------------------------------------------------------------
# TAB 4: Human Approval Queue
# ---------------------------------------------------------------------------
with tabs[3]:
    st.header("Human-in-the-Loop Approval Queue")

    # Show persisted banner from the previous Approve/Reject rerun
    banner = st.session_state.pop("hil_banner", None)
    if banner:
        level, msg = banner
        if level == "success":
            st.success(msg)
        else:
            st.warning(msg)

    with db.session() as s:
        aprs = list(
            s.execute(
                select(ApprovalRequest)
                .where(ApprovalRequest.user_id == user_id)
                .order_by(ApprovalRequest.created_at.desc())
            ).scalars()
        )
    if not aprs:
        st.info("No approval requests for this user.")
    else:
        for a in aprs:
            with st.container(border=True):
                st.markdown(
                    f"**{a.approval_id}** | Action: `{a.action_type}` | Risk: `{a.risk_level}` | Status: **{a.status}**"
                )
                st.write(a.summary)
                if a.compliance_notes:
                    st.write("**Compliance Notes:**")
                    for n in a.compliance_notes:
                        st.write(f"- {n}")
                if a.status == "PENDING":
                    note = st.text_input("Reviewer Note", key=f"note_{a.approval_id}")
                    c1, c2 = st.columns(2)
                    if c1.button("✅ Approve & Resume", key=f"app_{a.approval_id}", type="primary"):
                        out = orchestrator.decide_approval(a.approval_id, user_id, "APPROVED", note)
                        st.session_state["last_run"] = out
                        st.session_state["hil_banner"] = (
                            "success",
                            f"Approved `{a.approval_id}`! Workflow status is now **{out['status']}**.",
                        )
                        st.rerun()
                    if c2.button("❌ Reject", key=f"rej_{a.approval_id}"):
                        out = orchestrator.decide_approval(a.approval_id, user_id, "REJECTED", note)
                        st.session_state["last_run"] = out
                        st.session_state["hil_banner"] = (
                            "warning",
                            f"Rejected `{a.approval_id}` and recorded in PostgreSQL memory.",
                        )
                        st.rerun()

# ---------------------------------------------------------------------------
# TAB 6: PostgreSQL Memory & Multi-Agent Trace
# ---------------------------------------------------------------------------
with tabs[4]:
    st.header("PostgreSQL Per-User Isolated Memory & Execution Audit Trace")
    mem_query = st.text_input("Search this user's memory (optional keyword filter):")
    mem_hits = memory.retrieve(user_id=user_id, query=mem_query or None, top_k=30)
    if mem_hits:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Category": m.category,
                        "Content": m.content,
                        "Confidence": m.confidence,
                        "Status": m.verification_status,
                        "Sources": ", ".join(m.source_doc_ids),
                        "Expires At": m.expires_at,
                    }
                    for m in mem_hits
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No active memory entries for this user.")

    st.subheader("Recent Workflow Runs & Inter-Agent Messages")
    with db.session() as s:
        runs = list(
            s.execute(
                select(WorkflowRun)
                .where(WorkflowRun.user_id == user_id)
                .order_by(WorkflowRun.started_at.desc())
                .limit(10)
            ).scalars()
        )
    if runs:
        sel_run = st.selectbox("Inspect Run ID", [r.run_id for r in runs])
        with db.session() as s:
            msgs = list(
                s.execute(
                    select(AgentMessageRecord)
                    .where(AgentMessageRecord.run_id == sel_run)
                    .order_by(AgentMessageRecord.created_at.asc())
                ).scalars()
            )
            logs = list(
                s.execute(
                    select(ExecutionLog)
                    .where(ExecutionLog.run_id == sel_run)
                    .order_by(ExecutionLog.created_at.asc())
                ).scalars()
            )
        st.write("**Structured Inter-Agent Messages:**")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Sender": m.sender,
                        "Recipient": m.recipient,
                        "Type": m.message_type,
                        "Payload Summary": json.dumps(m.payload)[:160],
                    }
                    for m in msgs
                ]
            ),
            width="stretch",
            hide_index=True,
        )
        if logs:
            st.write("**Execution Telemetry Logs:**")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "Component": l.component,
                            "Event": l.event_type,
                            "Status": l.status,
                            "Duration (ms)": l.duration_ms,
                        }
                        for l in logs
                    ]
                ),
                width="stretch",
                hide_index=True,
            )

# ---------------------------------------------------------------------------
# TAB 7: Retrieval Recall@k & Reflexion Learning Benchmarks
# ---------------------------------------------------------------------------
with tabs[5]:
    st.header("Quantitative Benchmarks: Retrieval Recall@k & Reflexion Learning")
    c_ret, c_lrn = st.columns(2)

    with c_ret:
        st.subheader("1. Official KB Retrieval Evaluation (36 Queries)")
        if st.button("▶️ Run Recall@k Retrieval Benchmark", width="stretch"):
            qpath = settings.eval_dir / "retrieval_queries.json"
            queries = json.loads(qpath.read_text(encoding="utf-8"))
            retriever = HybridDocumentRetriever()
            ks = (1, 3, 5, 10)
            sums = {k: 0.0 for k in ks}
            mrr = 0.0
            for q in queries:
                rel = set(q["relevant_doc_ids"])
                hits = retriever.search(q["query"], top_k=10, include_superseded=("141" in q["query"]))
                ranked = [h.document.doc_id for h in hits]
                for idx, did in enumerate(ranked, start=1):
                    if did in rel:
                        mrr += 1.0 / idx
                        break
                for k in ks:
                    sums[k] += len(rel & set(ranked[:k])) / max(1, len(rel))
            n = len(queries)
            ret_metrics = {
                "Recall@1": round(sums[1] / n, 4),
                "Recall@3": round(sums[3] / n, 4),
                "Recall@5": round(sums[5] / n, 4),
                "Recall@10": round(sums[10] / n, 4),
                "MRR": round(mrr / n, 4),
            }
            st.session_state["ret_metrics"] = ret_metrics

        if "ret_metrics" in st.session_state:
            st.bar_chart(pd.Series(st.session_state["ret_metrics"]))
            st.json(st.session_state["ret_metrics"])

    with c_lrn:
        st.subheader("2. Measurable Learning: Reflexion (Before v1 vs After v2)")
        if st.button("🧠 Run Reflexion Learning Cycle on Held-Out Split", width="stretch"):
            rep = learning.run_reflexion_cycle()
            st.session_state["learn_report"] = rep

        if "learn_report" in st.session_state:
            rep = st.session_state["learn_report"]
            b = rep["before_v1_held_out"]
            a = rep["after_v2_held_out"]
            d = rep["improvement_delta_held_out"]
            m1, m2, m3 = st.columns(3)
            m1.metric("Held-Out F1", f"{a['f1']:.3f}", f"{d['f1_delta']:+.3f}")
            m2.metric("Held-Out Recall", f"{a['recall']:.3f}", f"{d['recall_delta']:+.3f}")
            m3.metric("Exact Match", f"{a['exact_match_rate']:.3f}", f"{d['exact_match_delta']:+.3f}")

            comp_df = pd.DataFrame(
                {
                    "Before (v1 Baseline)": [b["precision"], b["recall"], b["f1"], b["exact_match_rate"]],
                    "After (v2 Reflexion)": [a["precision"], a["recall"], a["f1"], a["exact_match_rate"]],
                },
                index=["Precision", "Recall", "F1", "Exact Match"],
            )
            st.bar_chart(comp_df)
            st.caption(
                f"Synthesized {rep['lessons_synthesized_count']} Reflexion lessons from "
                f"{rep['train_case_count']} training cases; evaluated on {rep['held_out_test_case_count']} strictly held-out cases."
            )
