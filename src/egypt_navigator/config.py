"""Application configuration and safety/execution limits."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

def _resolve_project_root() -> Path:
    env_root = os.getenv("APP_ROOT")
    if env_root:
        return Path(env_root)
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "data" / "knowledge_base").exists():
        return candidate
    if (Path.cwd() / "data" / "knowledge_base").exists():
        return Path.cwd()
    return candidate


PROJECT_ROOT = _resolve_project_root()
load_dotenv(PROJECT_ROOT / ".env", override=False)


@dataclass(frozen=True)
class Settings:
    """Centralized configuration for database, LLM, and agent guardrails."""

    project_root: Path = PROJECT_ROOT
    data_dir: Path = PROJECT_ROOT / "data"
    kb_dir: Path = PROJECT_ROOT / "data" / "knowledge_base"
    synthetic_dir: Path = PROJECT_ROOT / "data" / "synthetic_docs"
    eval_dir: Path = PROJECT_ROOT / "data" / "eval"
    uploads_dir: Path = PROJECT_ROOT / "data" / "uploads"

    # PostgreSQL primary database URL
    database_url: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://postgres@127.0.0.1:5432/egypt_navigator",
    )

    # LLM settings
    llm_provider: str = os.getenv("LLM_PROVIDER", "auto")
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    # Execution & safety limits
    max_orchestrator_steps: int = int(os.getenv("MAX_ORCHESTRATOR_STEPS", "14"))
    max_repeated_actions: int = int(os.getenv("MAX_REPEATED_ACTIONS", "2"))
    tool_timeout_seconds: float = float(os.getenv("TOOL_TIMEOUT_SECONDS", "15.0"))
    tool_max_retries: int = int(os.getenv("TOOL_MAX_RETRIES", "2"))
    context_token_budget: int = int(os.getenv("CONTEXT_TOKEN_BUDGET", "6000"))

    # Memory policies
    memory_default_ttl_days: int = int(os.getenv("MEMORY_DEFAULT_TTL_DAYS", "90"))
    memory_max_entries_per_category: int = int(
        os.getenv("MEMORY_MAX_ENTRIES_PER_CATEGORY", "50")
    )


def get_settings() -> Settings:
    """Return current application settings, reading live environment variables."""
    return Settings(
        database_url=os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://postgres@127.0.0.1:5432/egypt_navigator",
        ),
        llm_provider=os.getenv("LLM_PROVIDER", "auto"),
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        max_orchestrator_steps=int(os.getenv("MAX_ORCHESTRATOR_STEPS", "14")),
        max_repeated_actions=int(os.getenv("MAX_REPEATED_ACTIONS", "2")),
        tool_timeout_seconds=float(os.getenv("TOOL_TIMEOUT_SECONDS", "15.0")),
        tool_max_retries=int(os.getenv("TOOL_MAX_RETRIES", "2")),
        context_token_budget=int(os.getenv("CONTEXT_TOKEN_BUDGET", "6000")),
        memory_default_ttl_days=int(os.getenv("MEMORY_DEFAULT_TTL_DAYS", "90")),
        memory_max_entries_per_category=int(
            os.getenv("MEMORY_MAX_ENTRIES_PER_CATEGORY", "50")
        ),
    )
