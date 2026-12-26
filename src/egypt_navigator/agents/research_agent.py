"""B. Research Agent: Official Egyptian source retrieval, citations, and conflict detection."""

from __future__ import annotations

import time
from typing import Any

from egypt_navigator.agents.protocol import AgentMessage, SharedWorkflowState
from egypt_navigator.memory.manager import MemoryManager
from egypt_navigator.observability import (
    AGENT_DURATION,
    AGENT_EXECUTIONS_TOTAL,
    RETRIEVAL_SCORE_GAUGE,
    get_drift_detector,
    log_structured,
    traced_span,
)
from egypt_navigator.tools.registry import ToolRegistry


class ResearchAgent:
    """Queries official Egyptian sources, cites provenance, and detects outdated laws."""

    name = "ResearchAgent"

    def __init__(self, tools: ToolRegistry, memory: MemoryManager) -> None:
        self.tools = tools
        self.memory = memory

    def run(self, state: SharedWorkflowState) -> AgentMessage:
        t0 = time.perf_counter()
        with traced_span(
            "agent.ResearchAgent",
            {
                "agent.name": self.name,
                "case.legal_form": state.profile.legal_form,
                "case.activity_type": state.profile.activity_type,
                "prompt.version": state.prompt_version,
            },
        ) as span:
            msg = self._run_impl(state)
            elapsed = max(0.0, time.perf_counter() - t0)
            AGENT_EXECUTIONS_TOTAL.labels(
                agent=self.name, status="ok", prompt_version=state.prompt_version
            ).inc()
            AGENT_DURATION.labels(agent=self.name).observe(elapsed)
            top_score = float(state.research_findings.get("top_retrieval_score", 0.0))
            if top_score > 0:
                RETRIEVAL_SCORE_GAUGE.set(top_score)
                get_drift_detector().observe("retrieval_top_score", top_score)
            span.set_attribute("research.citations_count", len(state.citations))
            span.set_attribute("research.superseded_count", len(state.research_findings.get("superseded_alerts", [])))
            span.set_attribute("research.top_score", top_score)
            log_structured(
                component=self.name,
                event="AGENT_COMPLETED",
                run_id=state.run_id,
                citations=len(state.citations),
                top_score=top_score,
                duration_ms=round(elapsed * 1000, 2),
            )
            return msg

    def _run_impl(self, state: SharedWorkflowState) -> AgentMessage:
        profile = state.profile
        queries: list[tuple[str, str | None]] = [
            (
                f"Egypt {profile.legal_form.replace('_', ' ')} incorporation requirements documents GAFI ITDA",
                None,
            ),
            ("Egyptian Tax Authority tax card registration deadline 30 days proof of date", "ETA"),
            ("ETA e-invoicing e-receipt digital signature token Law 6 of 2025 simplified tax", "ETA"),
            ("ITDA commercial registry requirements Chamber of Commerce certificate", None),
        ]
        if profile.has_physical_shop:
            queries.append(("Law 154 of 2019 Public Shops operating license local licensing center", None))
        if profile.estimated_annual_turnover_egp >= 500_000 or profile.is_importer_or_exporter:
            queries.append(("VAT Law 67 of 2016 threshold 500000 EGP importer exporter", "ETA"))
        if profile.estimated_annual_turnover_egp <= 200_000_000:
            queries.append(("MSMEDA Law 152 of 2020 MSME classification incentives", "MSMEDA"))
        if profile.has_employees:
            queries.append(("NOSI Social Insurance Law 148 of 2019 employer Form 1 Form 2", "NOSI"))
        if profile.activity_type != "general_commercial":
            queries.append((f"prior sector approval {profile.activity_type.replace('_', ' ')}", None))
        if profile.mentions_legacy_law_141:
            queries.append(("Law 141 of 2004 superseded legacy small enterprise law", "MSMEDA"))

        # Use recalled long-term memories (prior error corrections / source refs) to enrich search
        prior_memories_used: list[str] = []
        for mem in state.recalled_memories:
            if mem.get("category") in {"error_correction", "source_ref", "decision"}:
                prior_memories_used.append(mem.get("content", "")[:160])
                if "141" in mem.get("content", "") and not profile.mentions_legacy_law_141:
                    queries.append(("Law 141 of 2004 superseded legacy small enterprise law", "MSMEDA"))

        seen_docs: dict[str, dict[str, Any]] = {}
        superseded_alerts: list[dict[str, str]] = []
        uncertainties: list[str] = []
        tool_errors: list[dict[str, Any]] = []

        for query_text, authority in queries:
            res = self.tools.call(
                "official_document_search",
                {
                    "query": query_text,
                    "top_k": 3,
                    "authority": authority,
                    "include_superseded": profile.mentions_legacy_law_141,
                },
            )
            if not res.ok:
                tool_errors.append(res.error.model_dump() if res.error else {"message": "search error"})
                continue

            for item in res.data.get("results", []):
                doc_id = item["doc_id"]
                if doc_id not in seen_docs or item["score"] > seen_docs[doc_id]["score"]:
                    seen_docs[doc_id] = item
            for alert in res.data.get("superseded_alerts", []):
                if alert not in superseded_alerts:
                    superseded_alerts.append(alert)
            for notice in res.data.get("uncertainty_notices", []):
                for note in notice.get("notes", []):
                    tagged = f"[{notice['authority']} / {notice['doc_id']}] {note}"
                    if tagged not in uncertainties:
                        uncertainties.append(tagged)

        # Separate confirmed vs partially verified vs superseded
        confirmed_docs = [
            d for d in seen_docs.values() if d["verification_status"] == "CONFIRMED"
        ]
        partially_verified_docs = [
            d for d in seen_docs.values() if d["verification_status"] == "PARTIALLY_VERIFIED"
        ]
        superseded_docs = [
            d for d in seen_docs.values() if d["verification_status"] == "SUPERSEDED"
        ]

        citations = [
            {
                "doc_id": d["doc_id"],
                "title": d["title"],
                "authority": d["authority"],
                "source_url": d["source_url"],
                "retrieval_date": d["retrieval_date"],
                "effective_date": d["effective_date"],
                "version": d["version"],
                "verification_status": d["verification_status"],
            }
            for d in sorted(seen_docs.values(), key=lambda x: x["score"], reverse=True)
        ]

        # Persist verified source references to PostgreSQL memory
        if citations:
            self.memory.write(
                user_id=state.user_id,
                case_id=state.case_id,
                category="source_ref",
                content=(
                    f"Retrieved {len(confirmed_docs)} confirmed and "
                    f"{len(partially_verified_docs)} partially-verified Egyptian official sources "
                    f"for {profile.legal_form} ({profile.activity_type})."
                ),
                structured_data={
                    "authorities": sorted({c["authority"] for c in citations}),
                    "doc_ids": [c["doc_id"] for c in citations],
                    "superseded_detected": [a["outdated_doc_id"] for a in superseded_alerts],
                },
                confidence=0.95,
                source_urls=sorted({c["source_url"] for c in citations}),
                source_doc_ids=[c["doc_id"] for c in citations],
                verification_status="CONFIRMED",
            )

        top_score = max((float(d.get("score", 0.0)) for d in seen_docs.values()), default=0.0)
        findings = {
            "authorities_identified": sorted({c["authority"] for c in citations}),
            "confirmed_count": len(confirmed_docs),
            "partially_verified_count": len(partially_verified_docs),
            "superseded_count": len(superseded_docs),
            "top_retrieval_score": round(top_score, 4),
            "superseded_alerts": superseded_alerts,
            "uncertainties": uncertainties,
            "citations": citations,
            "prior_memories_used": prior_memories_used,
            "tool_errors": tool_errors,
        }
        state.research_findings = findings
        state.citations = citations
        for u in uncertainties:
            if u not in state.uncertainties:
                state.uncertainties.append(u)

        return AgentMessage(
            sender=self.name,
            recipient="MainOrchestrator",
            message_type="RESEARCH_REPORT",
            payload=findings,
        )
