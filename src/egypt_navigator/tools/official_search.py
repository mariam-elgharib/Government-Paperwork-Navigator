"""Tool 1: Official Egyptian government procedural document search."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from egypt_navigator.knowledge.retriever import HybridDocumentRetriever
from egypt_navigator.tools.base import BaseTool


class OfficialSearchInput(BaseModel):
    query: str = Field(..., min_length=2, max_length=500)
    top_k: int = Field(default=5, ge=1, le=15)
    authority: str | None = Field(default=None)
    legal_form: str | None = Field(default=None)
    include_superseded: bool = Field(default=False)


class OfficialDocumentSearchTool(BaseTool[OfficialSearchInput]):
    name = "official_document_search"
    description = (
        "Searches verified official Egyptian government sources (GAFI, ITDA, ETA, "
        "MSMEDA, NOSI, Municipal Licensing) and returns cited documents with URLs, "
        "retrieval dates, versions, uncertainty notes, and outdated-law alerts."
    )
    input_model = OfficialSearchInput

    def __init__(self, retriever: HybridDocumentRetriever | None = None) -> None:
        self.retriever = retriever or HybridDocumentRetriever()

    def _run(self, params: OfficialSearchInput) -> dict[str, Any]:
        hits = self.retriever.search(
            query=params.query,
            top_k=params.top_k,
            authority=params.authority,
            legal_form=params.legal_form,
            include_superseded=params.include_superseded,
        )
        results: list[dict[str, Any]] = []
        superseded_alerts: list[dict[str, str]] = []
        uncertainty_notices: list[dict[str, Any]] = []

        for hit in hits:
            doc = hit.document
            results.append(
                {
                    "doc_id": doc.doc_id,
                    "title": doc.title,
                    "authority": doc.authority,
                    "source_url": doc.source_url,
                    "retrieval_date": doc.retrieval_date,
                    "effective_date": doc.effective_date,
                    "version": doc.version,
                    "verification_status": doc.verification_status,
                    "superseded_by": doc.superseded_by,
                    "score": hit.score,
                    "required_documents": doc.required_documents,
                    "deadlines_and_renewals": doc.deadlines_and_renewals,
                    "uncertainty_notes": doc.uncertainty_notes,
                    "excerpt": doc.content,
                }
            )
            if doc.verification_status == "SUPERSEDED":
                superseded_alerts.append(
                    {
                        "outdated_doc_id": doc.doc_id,
                        "superseded_by": doc.superseded_by or "UNKNOWN",
                        "warning": f"{doc.title} is SUPERSEDED by {doc.superseded_by}.",
                    }
                )
            if doc.uncertainty_notes:
                uncertainty_notices.append(
                    {
                        "doc_id": doc.doc_id,
                        "authority": doc.authority,
                        "notes": doc.uncertainty_notes,
                    }
                )

        return {
            "query": params.query,
            "result_count": len(results),
            "results": results,
            "superseded_alerts": superseded_alerts,
            "uncertainty_notices": uncertainty_notices,
        }
