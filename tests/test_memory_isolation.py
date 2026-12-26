"""Tests for PostgreSQL persistent memory, per-user isolation, write policies, and TTL."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.memory.manager import MemoryManager


def test_postgresql_dialect_is_active(pg_db: DatabaseManager) -> None:
    health = pg_db.health_check()
    assert health["status"] == "ok"
    assert health["dialect"] == "postgresql"


def test_strict_per_user_memory_isolation(memory: MemoryManager) -> None:
    memory.ensure_user("alice_eg")
    memory.ensure_user("bob_eg")

    memory.write(
        user_id="alice_eg",
        case_id="case_a",
        category="objective",
        content="Alice plans to open a bakery in Alexandria.",
        source_urls=["https://www.gafi.gov.eg"],
        source_doc_ids=["gafi_sole_proprietorship_v2"],
    )
    memory.write(
        user_id="bob_eg",
        case_id="case_b",
        category="objective",
        content="Bob plans to incorporate a software LLC in Cairo.",
        source_urls=["https://www.gafi.gov.eg"],
        source_doc_ids=["gafi_llc_v2"],
    )

    alice_hits = memory.retrieve(user_id="alice_eg", query="software LLC Cairo")
    assert all(h.user_id == "alice_eg" for h in alice_hits)
    assert not any("Bob" in h.content for h in alice_hits)

    bob_hits = memory.retrieve(user_id="bob_eg", query="bakery Alexandria")
    assert all(h.user_id == "bob_eg" for h in bob_hits)
    assert not any("Alice" in h.content for h in bob_hits)


def test_memory_write_policies_confidence_pii_dedup_and_ttl(memory: MemoryManager) -> None:
    # 1. Low-confidence write rejected
    low = memory.write(
        user_id="u_policy",
        category="verified_fact",
        content="Unverified rumor about fee waiver",
        confidence=0.20,
    )
    assert low.stored is False

    # 2. PII masking of 14-digit Egyptian National ID
    pii = memory.write(
        user_id="u_policy",
        category="document_meta",
        content="Uploaded National ID 29504120102345 for owner verification.",
        confidence=0.95,
    )
    assert pii.stored is True
    assert pii.pii_masked is True
    fetched = memory.retrieve(user_id="u_policy", categories=["document_meta"])
    assert "29504120102345" not in fetched[0].content
    assert "295*******2345" in fetched[0].content

    # 3. Deduplication
    dup = memory.write(
        user_id="u_policy",
        category="document_meta",
        content="Uploaded National ID 29504120102345 for owner verification.",
        confidence=0.99,
    )
    assert dup.stored is True
    assert dup.deduplicated is True

    # 4. TTL expiration filtering & purge
    expired_time = datetime.now(timezone.utc) - timedelta(days=2)
    memory.write(
        user_id="u_policy",
        category="pending_action",
        content="Old expired reminder that should not be retrieved",
        confidence=0.9,
        expires_at_override=expired_time,
    )
    active = memory.retrieve(user_id="u_policy", categories=["pending_action"])
    assert len(active) == 0

    purged = memory.purge_expired(user_id="u_policy")
    assert purged == 1
