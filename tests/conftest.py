"""Pytest fixtures connected to local PostgreSQL 16 test database."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

# Silence external OTLP/Loki background network exports during local host pytest runs
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("LOKI_URL", "")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.memory.manager import MemoryManager
from egypt_navigator.tools.registry import ToolRegistry

TEST_DB_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://postgres@127.0.0.1:5432/egypt_navigator_test",
)


@pytest.fixture(scope="session", autouse=True)
def seed_synthetic_artifacts() -> None:
    """Ensure synthetic test PDFs and PNG scan exist before running tests."""
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "seed_knowledge_base.py")],
        check=True,
    )


@pytest.fixture(scope="function")
def pg_db() -> DatabaseManager:
    """Provide a clean PostgreSQL schema for each test."""
    db = DatabaseManager(database_url=TEST_DB_URL)
    db.drop_tables()
    db.create_tables()
    return db


@pytest.fixture
def tools(pg_db: DatabaseManager) -> ToolRegistry:
    return ToolRegistry(db=pg_db)


@pytest.fixture
def memory(pg_db: DatabaseManager) -> MemoryManager:
    return MemoryManager(db=pg_db)
