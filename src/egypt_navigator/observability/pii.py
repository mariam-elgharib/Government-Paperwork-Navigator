"""Telemetry PII redaction ensuring zero sensitive personal data leaks to OTel, Loki, or Prometheus."""

from __future__ import annotations

import re
from typing import Any

# Egyptian 14-digit National ID (starts with 2 or 3)
EGYPT_NID_RE = re.compile(r"\b([23]\d{2})(\d{7})(\d{4})\b")
# Egyptian mobile numbers (+2010/11/12/15... or 010/011/012/015...)
EGYPT_PHONE_RE = re.compile(r"(?:\+?20|0)1[0125]\d{8}\b")
# Email addresses
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
# Passport numbers (e.g., A12345678)
PASSPORT_RE = re.compile(r"\b(?:Passport(?:\s*No\.?)?\s*[:\-]?\s*)([A-Z]\d{7,9})\b", re.I)

SENSITIVE_KEYS = frozenset(
    {
        "national_id",
        "nid",
        "passport",
        "passport_number",
        "full_name",
        "owner_name",
        "tenant_name",
        "address",
        "business_address",
        "phone",
        "mobile",
        "email",
        "raw_text",
        "raw_text_excerpt",
        "password",
        "api_key",
        "token",
        "authorization",
        "secret",
    }
)


def redact_pii_text(text: str) -> str:
    """Scrub Egyptian National IDs, phones, emails, and passport numbers from free text."""
    if not text:
        return text
    out = EGYPT_NID_RE.sub(r"[REDACTED_NID_\3]", text)
    out = EGYPT_PHONE_RE.sub("[REDACTED_PHONE]", out)
    out = EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = PASSPORT_RE.sub("Passport: [REDACTED_PASSPORT]", out)
    return out


def redact_pii_value(value: Any, key_hint: str | None = None) -> Any:
    """Recursively redact sensitive keys and PII patterns from nested telemetry payloads."""
    if key_hint and key_hint.lower() in SENSITIVE_KEYS:
        return "[REDACTED_PII]"
    if isinstance(value, str):
        return redact_pii_text(value)
    if isinstance(value, dict):
        return {str(k): redact_pii_value(v, key_hint=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_pii_value(item) for item in value]
    return value


def sanitize_span_attributes(attrs: dict[str, Any]) -> dict[str, str | int | float | bool]:
    """Produce OTel-safe primitive attributes with all PII redacted."""
    clean: dict[str, str | int | float | bool] = {}
    for k, v in attrs.items():
        if v is None:
            continue
        redacted = redact_pii_value(v, key_hint=k)
        if isinstance(redacted, (bool, int, float)):
            clean[k] = redacted
        elif isinstance(redacted, str):
            clean[k] = redacted[:512]
        else:
            clean[k] = redact_pii_text(str(redacted))[:512]
    return clean
