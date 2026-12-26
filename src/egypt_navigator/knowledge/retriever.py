"""Hybrid BM25 + TF-IDF retriever over official Egyptian procedural documents."""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from egypt_navigator.knowledge.catalog import KnowledgeBaseCatalog, OfficialDocument

TOKEN_RE = re.compile(r"[\w\u0600-\u06FF]+", flags=re.UNICODE)


def tokenize(text: str) -> list[str]:
    return [tok.lower() for tok in TOKEN_RE.findall(text)]


@dataclass
class RetrievalHit:
    document: OfficialDocument
    score: float
    bm25_score: float
    tfidf_score: float
    keyword_boost: float


class HybridDocumentRetriever:
    """Combines BM25Okapi + word/char TF-IDF + exact authority/law keyword boost."""

    def __init__(self, catalog: KnowledgeBaseCatalog | None = None) -> None:
        self.catalog = catalog or KnowledgeBaseCatalog()
        self._docs = self.catalog.documents
        self._texts = [doc.searchable_text() for doc in self._docs]
        self._tokenized = [tokenize(t) for t in self._texts]
        self._bm25 = BM25Okapi(self._tokenized)

        self._word_vec = TfidfVectorizer(
            ngram_range=(1, 2),
            token_pattern=r"(?u)[\w\u0600-\u06FF]+",
            lowercase=True,
        )
        self._word_matrix = self._word_vec.fit_transform(self._texts)

        self._char_vec = TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(3, 5),
            lowercase=True,
        )
        self._char_matrix = self._char_vec.fit_transform(self._texts)

    def search(
        self,
        query: str,
        top_k: int = 5,
        authority: str | None = None,
        legal_form: str | None = None,
        include_superseded: bool = False,
    ) -> list[RetrievalHit]:
        """Search official documents and return top-k ranked hits with score breakdown."""
        q_tokens = tokenize(query)
        q_lower = query.lower()

        raw_bm25 = self._bm25.get_scores(q_tokens) if q_tokens else np.zeros(len(self._docs))
        max_bm25 = float(np.max(raw_bm25)) if len(raw_bm25) and np.max(raw_bm25) > 0 else 1.0
        norm_bm25 = raw_bm25 / max_bm25

        word_sims = cosine_similarity(self._word_vec.transform([query]), self._word_matrix)[0]
        char_sims = cosine_similarity(self._char_vec.transform([query]), self._char_matrix)[0]
        tfidf_scores = 0.72 * word_sims + 0.28 * char_sims

        hits: list[RetrievalHit] = []
        for idx, doc in enumerate(self._docs):
            if not include_superseded and doc.verification_status == "SUPERSEDED":
                # Keep superseded doc retrievable ONLY if the query explicitly mentions it (e.g. Law 141)
                if "141" not in q_lower and "outdated" not in q_lower and "superseded" not in q_lower:
                    continue
            if authority and doc.authority.lower() != authority.lower():
                continue
            if legal_form and doc.applicable_legal_forms and legal_form not in doc.applicable_legal_forms:
                continue

            kw_hits = sum(1 for kw in doc.keywords if kw.lower() in q_lower)
            kw_boost = min(0.35, kw_hits * 0.12)
            # Slight penalty for superseded docs unless explicitly queried
            superseded_penalty = 0.25 if doc.verification_status == "SUPERSEDED" else 0.0

            combined = (
                0.45 * float(norm_bm25[idx])
                + 0.45 * float(tfidf_scores[idx])
                + kw_boost
                - superseded_penalty
            )
            hits.append(
                RetrievalHit(
                    document=doc,
                    score=round(combined, 4),
                    bm25_score=round(float(norm_bm25[idx]), 4),
                    tfidf_score=round(float(tfidf_scores[idx]), 4),
                    keyword_boost=round(kw_boost, 4),
                )
            )

        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]
