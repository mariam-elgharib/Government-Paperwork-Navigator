"""Loader and schema for verified official Egyptian government procedural documents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from egypt_navigator.config import get_settings


class OfficialDocument(BaseModel):
    """Represents a versioned official procedural document with provenance metadata."""

    doc_id: str
    title: str
    authority: str
    source_url: str
    retrieval_date: str
    effective_date: str | None = None
    version: str
    verification_status: str = Field(
        description="CONFIRMED, PARTIALLY_VERIFIED, SUPERSEDED, or UNVERIFIED"
    )
    superseded_by: str | None = None
    uncertainty_notes: list[str] = Field(default_factory=list)
    applicable_legal_forms: list[str] = Field(default_factory=list)
    required_documents: list[str] = Field(default_factory=list)
    deadlines_and_renewals: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    content: str

    def searchable_text(self) -> str:
        parts = [
            self.title,
            self.authority,
            " ".join(self.keywords),
            " ".join(self.applicable_legal_forms),
            " ".join(self.required_documents),
            " ".join(self.deadlines_and_renewals),
            self.content,
        ]
        return " ".join(parts)


class KnowledgeBaseCatalog:
    """Loads and queries the official Egyptian procedural knowledge base."""

    def __init__(self, corpus_path: Path | None = None) -> None:
        self.corpus_path = corpus_path or (get_settings().kb_dir / "corpus.json")
        self._documents: list[OfficialDocument] = []
        self._by_id: dict[str, OfficialDocument] = {}
        self.reload()

    def reload(self) -> None:
        raw: list[dict[str, Any]] = json.loads(
            self.corpus_path.read_text(encoding="utf-8")
        )
        self._documents = [OfficialDocument.model_validate(item) for item in raw]
        self._by_id = {doc.doc_id: doc for doc in self._documents}

    @property
    def documents(self) -> list[OfficialDocument]:
        return list(self._documents)

    def get(self, doc_id: str) -> OfficialDocument | None:
        return self._by_id.get(doc_id)

    def detect_superseded(self, doc_ids: list[str]) -> list[dict[str, str]]:
        """Identify outdated/superseded documents and return their active replacements."""
        warnings: list[dict[str, str]] = []
        for did in doc_ids:
            doc = self._by_id.get(did)
            if doc and doc.verification_status == "SUPERSEDED":
                warnings.append(
                    {
                        "outdated_doc_id": doc.doc_id,
                        "outdated_title": doc.title,
                        "superseded_by": doc.superseded_by or "UNKNOWN",
                        "note": (
                            doc.uncertainty_notes[0]
                            if doc.uncertainty_notes
                            else "Document has been superseded by newer legislation."
                        ),
                    }
                )
        return warnings
