"""PostgreSQL-backed persistent memory with per-user isolation, write policies, and TTL."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from rank_bm25 import BM25Okapi
from sqlalchemy import delete, or_, select

from egypt_navigator.config import get_settings
from egypt_navigator.db.models import MemoryEntry, UserProfile
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.observability.pii import redact_pii_value

ALLOWED_MEMORY_CATEGORIES = frozenset(
    {
        "profile",
        "objective",
        "document_meta",
        "verified_fact",
        "completed_step",
        "pending_action",
        "decision",
        "error_correction",
        "source_ref",
    }
)

CATEGORY_DEFAULT_TTL_DAYS: dict[str, int] = {
    "profile": 365,
    "objective": 180,
    "document_meta": 180,
    "verified_fact": 120,
    "completed_step": 365,
    "pending_action": 30,
    "decision": 180,
    "error_correction": 365,
    "source_ref": 60,
}

# 14-digit Egyptian National ID pattern
EGYPT_NID_RE = re.compile(r"\b([23]\d{2})(\d{7})(\d{4})\b")


def mask_sensitive_text(text: str) -> str:
    """Mask middle digits of Egyptian National IDs in free-text memory entries."""
    return EGYPT_NID_RE.sub(r"\1*******\3", text)


@dataclass
class MemoryWriteResult:
    stored: bool
    reason: str
    memory_id: str | None = None
    deduplicated: bool = False
    pii_masked: bool = False
    expires_at: str | None = None


@dataclass
class MemorySearchHit:
    memory_id: str
    user_id: str
    case_id: str | None
    category: str
    content: str
    structured_data: dict[str, Any]
    confidence: float
    source_urls: list[str]
    source_doc_ids: list[str]
    verification_status: str
    score: float
    created_at: str
    expires_at: str | None


class MemoryManager:
    """Enforces per-user isolation, write/TTL policies, and source-attributed retrieval."""

    MIN_WRITE_CONFIDENCE = 0.45

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db
        self.settings = get_settings()

    def ensure_user(
        self,
        user_id: str,
        display_name: str = "Citizen User",
        nationality: str = "Egyptian",
        preferred_language: str = "en",
        preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create or fetch an isolated user profile in PostgreSQL."""
        if not user_id or not user_id.strip():
            raise ValueError("user_id must be a non-empty string")
        with self.db.session() as session:
            user = session.get(UserProfile, user_id)
            if user is None:
                user = UserProfile(
                    user_id=user_id,
                    display_name=display_name,
                    nationality=nationality,
                    preferred_language=preferred_language,
                    preferences=preferences or {},
                )
                session.add(user)
                session.flush()
            return {
                "user_id": user.user_id,
                "display_name": user.display_name,
                "nationality": user.nationality,
                "preferred_language": user.preferred_language,
                "preferences": user.preferences,
            }

    def write(
        self,
        user_id: str,
        category: str,
        content: str,
        case_id: str | None = None,
        structured_data: dict[str, Any] | None = None,
        confidence: float = 1.0,
        source_urls: list[str] | None = None,
        source_doc_ids: list[str] | None = None,
        verification_status: str = "CONFIRMED",
        ttl_days: int | None = None,
        expires_at_override: datetime | None = None,
    ) -> MemoryWriteResult:
        """Write a memory entry subject to category, confidence, PII, dedup, and quota policies."""
        if not user_id or not user_id.strip():
            return MemoryWriteResult(stored=False, reason="Rejected: empty user_id")
        if category not in ALLOWED_MEMORY_CATEGORIES:
            return MemoryWriteResult(
                stored=False,
                reason=f"Rejected: unsupported category '{category}'",
            )
        if confidence < self.MIN_WRITE_CONFIDENCE:
            return MemoryWriteResult(
                stored=False,
                reason=(
                    f"Rejected by write policy: confidence {confidence:.2f} "
                    f"< minimum {self.MIN_WRITE_CONFIDENCE:.2f}"
                ),
            )
        if not content or not content.strip():
            return MemoryWriteResult(stored=False, reason="Rejected: empty content")

        masked_content = mask_sensitive_text(content.strip())
        pii_masked = masked_content != content.strip()
        content_hash = hashlib.sha256(
            f"{user_id}|{case_id or ''}|{category}|{masked_content}".encode("utf-8")
        ).hexdigest()

        now = datetime.now(timezone.utc)
        effective_ttl = (
            ttl_days
            if ttl_days is not None
            else CATEGORY_DEFAULT_TTL_DAYS.get(category, self.settings.memory_default_ttl_days)
        )
        expires_at = (
            expires_at_override
            if expires_at_override is not None
            else (now + timedelta(days=effective_ttl) if effective_ttl > 0 else None)
        )

        with self.db.session() as session:
            existing = session.execute(
                select(MemoryEntry).where(
                    MemoryEntry.user_id == user_id,
                    MemoryEntry.category == category,
                    MemoryEntry.content_hash == content_hash,
                )
            ).scalar_one_or_none()

            if existing is not None:
                # Refresh expiration & confidence if higher
                existing.expires_at = expires_at
                existing.confidence = max(existing.confidence, confidence)
                if source_urls:
                    existing.source_urls = sorted(set(existing.source_urls or []) | set(source_urls))
                if source_doc_ids:
                    existing.source_doc_ids = sorted(
                        set(existing.source_doc_ids or []) | set(source_doc_ids)
                    )
                session.flush()
                return MemoryWriteResult(
                    stored=True,
                    reason="Deduplicated and refreshed existing memory entry",
                    memory_id=existing.memory_id,
                    deduplicated=True,
                    pii_masked=pii_masked,
                    expires_at=expires_at.isoformat() if expires_at else None,
                )

            # Enforce per-user per-category quota
            existing_rows = list(
                session.execute(
                    select(MemoryEntry)
                    .where(
                        MemoryEntry.user_id == user_id,
                        MemoryEntry.category == category,
                    )
                    .order_by(MemoryEntry.created_at.asc())
                ).scalars()
            )
            quota = self.settings.memory_max_entries_per_category
            if len(existing_rows) >= quota:
                to_evict = existing_rows[: len(existing_rows) - quota + 1]
                for row in to_evict:
                    session.delete(row)

            entry = MemoryEntry(
                user_id=user_id,
                case_id=case_id,
                category=category,
                content=masked_content,
                structured_data=redact_pii_value(structured_data or {}),
                confidence=confidence,
                source_urls=source_urls or [],
                source_doc_ids=source_doc_ids or [],
                verification_status=verification_status,
                content_hash=content_hash,
                expires_at=expires_at,
            )
            session.add(entry)
            session.flush()
            return MemoryWriteResult(
                stored=True,
                reason="Stored in PostgreSQL persistent memory",
                memory_id=entry.memory_id,
                deduplicated=False,
                pii_masked=pii_masked,
                expires_at=expires_at.isoformat() if expires_at else None,
            )

    def retrieve(
        self,
        user_id: str,
        query: str | None = None,
        case_id: str | None = None,
        categories: list[str] | None = None,
        top_k: int = 10,
        include_expired: bool = False,
    ) -> list[MemorySearchHit]:
        """Strictly user-isolated retrieval with expiration filtering and relevance ranking."""
        if not user_id or not user_id.strip():
            raise ValueError("user_id is required for isolated memory retrieval")

        now = datetime.now(timezone.utc)
        with self.db.session() as session:
            stmt = select(MemoryEntry).where(MemoryEntry.user_id == user_id)
            if case_id is not None:
                stmt = stmt.where(
                    or_(MemoryEntry.case_id == case_id, MemoryEntry.case_id.is_(None))
                )
            if categories:
                stmt = stmt.where(MemoryEntry.category.in_(categories))
            if not include_expired:
                stmt = stmt.where(
                    or_(MemoryEntry.expires_at.is_(None), MemoryEntry.expires_at > now)
                )
            stmt = stmt.order_by(MemoryEntry.created_at.desc())
            rows = list(session.execute(stmt).scalars())

        if not rows:
            return []

        query_tokens = re.findall(r"[\w\u0600-\u06FF]+", (query or "").lower())
        query_set = set(query_tokens)

        bm25_norm: list[float] = [0.0] * len(rows)
        if query_tokens and rows:
            corpus_tokens = [
                re.findall(
                    r"[\w\u0600-\u06FF]+",
                    f"{r.category} {r.content} {' '.join(r.source_doc_ids or [])}".lower(),
                )
                or ["_empty_"]
                for r in rows
            ]
            bm25 = BM25Okapi(corpus_tokens)
            raw_scores = [float(s) for s in bm25.get_scores(query_tokens)]
            max_s = max(raw_scores) if raw_scores else 0.0
            if max_s > 0:
                bm25_norm = [s / max_s for s in raw_scores]

        hits: list[MemorySearchHit] = []
        for idx, row in enumerate(rows):
            if query_set:
                doc_tokens = set(
                    re.findall(
                        r"[\w\u0600-\u06FF]+",
                        f"{row.category} {row.content} {' '.join(row.source_doc_ids or [])}".lower(),
                    )
                )
                overlap = len(query_set & doc_tokens)
                lexical = overlap / max(1, len(query_set))
                score = round(0.45 * bm25_norm[idx] + 0.35 * lexical + 0.20 * float(row.confidence), 4)
            else:
                score = round(float(row.confidence), 4)

            hits.append(
                MemorySearchHit(
                    memory_id=row.memory_id,
                    user_id=row.user_id,
                    case_id=row.case_id,
                    category=row.category,
                    content=row.content,
                    structured_data=row.structured_data or {},
                    confidence=row.confidence,
                    source_urls=row.source_urls or [],
                    source_doc_ids=row.source_doc_ids or [],
                    verification_status=row.verification_status,
                    score=score,
                    created_at=row.created_at.isoformat() if row.created_at else "",
                    expires_at=row.expires_at.isoformat() if row.expires_at else None,
                )
            )

        if query_tokens:
            hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]

    def purge_expired(self, user_id: str | None = None) -> int:
        """Delete expired memory entries (optionally scoped to a single user)."""
        now = datetime.now(timezone.utc)
        with self.db.session() as session:
            stmt = delete(MemoryEntry).where(
                MemoryEntry.expires_at.is_not(None),
                MemoryEntry.expires_at <= now,
            )
            if user_id:
                stmt = stmt.where(MemoryEntry.user_id == user_id)
            result = session.execute(stmt)
            return int(result.rowcount or 0)
