"""Filesystem sandboxing helper preventing path traversal and arbitrary host file reads."""

from __future__ import annotations

import tempfile
from pathlib import Path

from egypt_navigator.config import get_settings


def allowed_document_roots() -> tuple[Path, ...]:
    settings = get_settings()
    roots = [
        settings.uploads_dir.resolve(),
        settings.synthetic_dir.resolve(),
        settings.kb_dir.resolve(),
        Path(tempfile.gettempdir()).resolve(),
    ]
    return tuple(roots)


def validate_sandboxed_file_path(raw_path: str) -> Path:
    """Resolve raw_path and ensure it lies strictly inside an approved document directory."""
    if not raw_path or "\x00" in raw_path:
        raise ValueError("SANDBOX_VIOLATION: Invalid or null-byte file path rejected.")
    resolved = Path(raw_path).resolve()
    roots = allowed_document_roots()
    for root in roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    raise ValueError(
        "SANDBOX_VIOLATION: File access denied outside sandboxed document directories "
        f"(uploads, synthetic_docs, knowledge_base, temp). Rejected path: {resolved.name}"
    )
