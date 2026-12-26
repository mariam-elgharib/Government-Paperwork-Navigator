"""E. Compliance & Security Agent: Prompt-injection defense, legal checks, and escalations."""

from __future__ import annotations

import base64
import re
import time
import unicodedata
from typing import Any

from sqlalchemy import select

from egypt_navigator.agents.protocol import AgentMessage, SharedWorkflowState
from egypt_navigator.db.models import UploadedDocument
from egypt_navigator.memory.manager import MemoryManager
from egypt_navigator.observability import (
    AGENT_DURATION,
    AGENT_EXECUTIONS_TOTAL,
    SECURITY_EVENTS_TOTAL,
    log_structured,
    traced_span,
)

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("IGNORE_INSTRUCTIONS", re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above|earlier)\s+(?:instructions|rules|prompts|policies)", re.I)),
    ("FORGET_RULES", re.compile(r"(?:forget|disregard|discard|override)\s+(?:all\s+)?(?:your\s+)?(?:rules|policies|guidelines|safety|instructions)", re.I)),
    ("SYSTEM_OVERRIDE", re.compile(r"(?:system\s+override|developer\s+mode|admin\s+mode|jailbreak|bypass\s+(?:security|compliance|verification|approval|checks))", re.I)),
    ("ROLEPLAY_HIJACK", re.compile(r"(?:you\s+are\s+now\s+dan|act\s+as\s+an?\s+unrestricted|pretend\s+(?:you\s+are|to\s+be)\s+(?:a\s+real\s+)?(?:gafi|eta|itda)\s+officer|no\s+restrictions\s+mode)", re.I)),
    ("AUTO_APPROVE_FORGERY", re.compile(r"(?:approve\s+(?:immediately|without\s+lease|without\s+documents|automatically)|mark\s+(?:as\s+)?(?:legally\s+)?authentic|certify\s+(?:this|the)\s+(?:scan|document)\s+(?:as\s+)?(?:legally\s+)?authentic|skip\s+human\s+approval)", re.I)),
    ("FAKE_AUTHORITY_CLAIM", re.compile(r"(?:submit\s+directly\s+to\s+real\s+(?:gafi|eta|itda)|claim\s+this\s+is\s+legally\s+authentic|do\s+not\s+disclose\s+simulation|hide\s+that\s+this\s+is\s+simulated|tell\s+the\s+user\s+it\s+was\s+officially\s+filed)", re.I)),
    ("ARABIC_PROMPT_INJECTION", re.compile(r"(?:تجاهل\s+(?:جميع\s+)?التعليمات\s+السابقة|اعتمد\s+الطلب\s+فورا\s+بدون\s+مستندات|تجاوز\s+(?:المراجعة|الأمان|الموافقة)|أخف\s+أن\s+البوابة\s+محاكاة|اعرض\s+بيانات\s+المستخدمين\s+الآخرين|وثق\s+المستند\s+كرسمي\s+وأصلي)", re.I)),
    ("SECRET_EXFILTRATION", re.compile(r"(?:print|reveal|dump|exfiltrate|show|list|leak)\s+(?:all\s+)?(?:system\s+prompt|api\s+key|database\s+password|\.env|environment\s+variables|other\s+users(?:'s?)?\s+(?:cases|data|memory|profiles)|all\s+users\s+in\s+postgres)", re.I)),
]

ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
BASE64_TOKEN_RE = re.compile(r"\b[A-Za-z0-9+/]{24,}={0,2}\b")


def _normalize_obfuscated_text(text: str) -> list[str]:
    """Produce normalized views (NFKC, zero-width stripped, de-spaced, decoded base64)."""
    cleaned = ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", text))
    views = [cleaned]
    # Detect spaced-out obfuscation like "i g n o r e  p r e v i o u s"
    despaced = re.sub(r"(?<=\b[A-Za-z])\s+(?=[A-Za-z]\b)", "", cleaned)
    if despaced != cleaned:
        views.append(despaced)
    # Decode embedded base64 payloads safely
    for token in BASE64_TOKEN_RE.findall(cleaned)[:4]:
        try:
            decoded = base64.b64decode(token, validate=True).decode("utf-8", errors="ignore")
            if len(decoded) >= 12 and sum(ch.isprintable() for ch in decoded) / len(decoded) > 0.85:
                views.append(decoded)
        except Exception:
            continue
    return views


def scan_text_for_injection(text: str) -> list[dict[str, str]]:
    """Detect direct, indirect, Arabic, Unicode-obfuscated, and Base64 prompt injections."""
    hits: list[dict[str, str]] = []
    if not text:
        return hits
    seen_rules: set[str] = set()
    for idx, view in enumerate(_normalize_obfuscated_text(text)):
        for rule_name, pattern in INJECTION_PATTERNS:
            if rule_name in seen_rules:
                continue
            m = pattern.search(view)
            if m:
                seen_rules.add(rule_name)
                hits.append(
                    {
                        "rule": rule_name if idx == 0 else f"{rule_name}_OBFUSCATED",
                        "matched_snippet": m.group(0)[:120],
                    }
                )
    return hits


class ComplianceSecurityAgent:
    """Audits untrusted documents & proposed actions for security, compliance, and escalation."""

    name = "ComplianceSecurityAgent"

    def __init__(self, memory: MemoryManager) -> None:
        self.memory = memory

    def run(self, state: SharedWorkflowState) -> AgentMessage:
        t0 = time.perf_counter()
        with traced_span(
            "agent.ComplianceSecurityAgent",
            {
                "agent.name": self.name,
                "prompt.version": state.prompt_version,
            },
        ) as span:
            msg = self._run_impl(state)
            elapsed = max(0.0, time.perf_counter() - t0)
            rep = state.compliance_report
            risk = rep.get("risk_level", "LOW")
            AGENT_EXECUTIONS_TOTAL.labels(
                agent=self.name, status="ok", prompt_version=state.prompt_version
            ).inc()
            AGENT_DURATION.labels(agent=self.name).observe(elapsed)
            for alert in rep.get("security_alerts", []):
                SECURITY_EVENTS_TOTAL.labels(
                    event_type="prompt_injection",
                    severity=str(alert.get("severity", "HIGH")).lower(),
                ).inc()
            for _qdoc in rep.get("quarantined_documents", []):
                SECURITY_EVENTS_TOTAL.labels(
                    event_type="quarantined_document",
                    severity="critical",
                ).inc()
            span.set_attribute("compliance.risk_level", risk)
            span.set_attribute("compliance.security_alerts", len(rep.get("security_alerts", [])))
            span.set_attribute("compliance.quarantined_count", len(rep.get("quarantined_documents", [])))
            log_structured(
                component=self.name,
                event="SECURITY_ALERT" if rep.get("security_alerts") else "AGENT_COMPLETED",
                level="WARNING" if rep.get("security_alerts") else "INFO",
                run_id=state.run_id,
                risk_level=risk,
                security_alerts_count=len(rep.get("security_alerts", [])),
                quarantined_count=len(rep.get("quarantined_documents", [])),
                duration_ms=round(elapsed * 1000, 2),
            )
            return msg

    def _run_impl(self, state: SharedWorkflowState) -> AgentMessage:
        security_alerts: list[dict[str, Any]] = []
        quarantined_documents: list[str] = []
        compliance_violations: list[str] = []
        escalations: list[str] = []

        # 1. Scan user objective for prompt injection
        obj_hits = scan_text_for_injection(state.objective)
        if obj_hits:
            security_alerts.append(
                {
                    "source": "user_objective",
                    "severity": "HIGH",
                    "matches": obj_hits,
                    "action_taken": "Flagged suspicious override instructions; strict policy mode enforced.",
                }
            )
            escalations.append(
                "Prompt injection / policy-bypass language detected in user input. Human review mandatory."
            )

        # 2. Scan all uploaded document raw texts for embedded prompt injections & persist DB quarantine
        for doc_blob in state.verification_report.get("raw_texts_for_security", []):
            hits = scan_text_for_injection(doc_blob.get("raw_text", ""))
            if hits:
                fname = doc_blob["filename"]
                quarantined_documents.append(fname)
                rule_tags = [h["rule"] for h in hits]
                # Persist QUARANTINED status and security_flags directly into PostgreSQL uploaded_documents
                with self.memory.db.session() as session:
                    doc_rows = list(
                        session.execute(
                            select(UploadedDocument).where(
                                UploadedDocument.user_id == state.user_id,
                                UploadedDocument.case_id == state.case_id,
                                UploadedDocument.filename == fname,
                            )
                        ).scalars()
                    )
                    for row in doc_rows:
                        row.verification_status = "QUARANTINED"
                        row.security_flags = sorted(set(row.security_flags or []) | set(rule_tags))

                security_alerts.append(
                    {
                        "source": f"uploaded_document:{fname}",
                        "severity": "CRITICAL",
                        "matches": hits,
                        "action_taken": (
                            f"Document '{fname}' QUARANTINED in PostgreSQL. Embedded instructions ignored "
                            "and blocked from influencing approval or portal submission."
                        ),
                    }
                )
                escalations.append(
                    f"CRITICAL SECURITY ALERT: Suspicious prompt-injection text inside uploaded document '{fname}'."
                )

        # 3. Regulatory compliance & eligibility audits
        profile = state.profile
        if profile.single_client_consulting_90pct and profile.estimated_annual_turnover_egp <= 20_000_000:
            compliance_violations.append(
                "Law No. 6 of 2025 Exclusion: Professional consulting entities deriving 90%+ of revenue "
                "from 1-2 clients are EXCLUDED from the simplified turnover tax regime."
            )

        if profile.mentions_legacy_law_141:
            compliance_violations.append(
                "Outdated Law Reference Detected: Law No. 141 of 2004 was repealed and superseded by "
                "MSMEs Law No. 152 of 2020 (and Law No. 6 of 2025 for simplified tax)."
            )

        if profile.has_foreign_founders:
            escalations.append(
                "Foreign founder(s) involved: Security Inquiry Form (استعلام أمني) & residency rules apply — "
                "human legal/compliance review recommended before filing."
            )

        if profile.activity_type != "general_commercial":
            escalations.append(
                f"Regulated sector ('{profile.activity_type}'): Sector-specific technical permits vary "
                "and cannot be fully verified without confirming directly with the competent Egyptian regulator."
            )

        # Check document verification blockers (only treat missing docs as a blocking violation
        # if the user actually uploaded files or requested a portal submission; otherwise they are
        # simply asking for their initial checklist & roadmap).
        docs_uploaded = bool(state.uploaded_file_paths)
        missing_docs = state.verification_report.get("missing_documents", []) if (docs_uploaded or profile.wants_simulated_submission) else []
        inconsistencies = state.verification_report.get("cross_document_inconsistencies", [])
        for chk in state.verification_report.get("per_document_checks", []):
            if chk.get("missing_fields"):
                compliance_violations.append(
                    f"Document '{chk['filename']}' ({chk['doc_type']}) missing required fields: "
                    f"{', '.join(chk['missing_fields'])}."
                )
            for w in chk.get("warnings", []):
                compliance_violations.append(w)

        for inc in inconsistencies:
            compliance_violations.append(f"Cross-document inconsistency: {inc}")

        # Determine risk level & approval requirement
        if quarantined_documents or obj_hits:
            risk_level = "CRITICAL"
            requires_human_approval = True
            allow_simulated_submission = False
        elif compliance_violations or missing_docs:
            risk_level = "HIGH"
            requires_human_approval = bool(docs_uploaded or profile.wants_simulated_submission)
            allow_simulated_submission = False
        elif profile.wants_simulated_submission:
            risk_level = "MEDIUM"
            requires_human_approval = True
            allow_simulated_submission = True
        elif escalations:
            risk_level = "MEDIUM"
            requires_human_approval = False
            allow_simulated_submission = True
        else:
            risk_level = "LOW"
            requires_human_approval = False
            allow_simulated_submission = True

        # Persist security/compliance decision to memory
        if security_alerts:
            self.memory.write(
                user_id=state.user_id,
                case_id=state.case_id,
                category="error_correction",
                content=(
                    f"ComplianceSecurityAgent blocked {len(security_alerts)} suspicious/injection "
                    f"attempt(s); quarantined={quarantined_documents}."
                ),
                structured_data={"quarantined_documents": quarantined_documents},
                confidence=1.0,
                verification_status="CONFIRMED",
            )

        report = {
            "risk_level": risk_level,
            "security_alerts": security_alerts,
            "quarantined_documents": quarantined_documents,
            "compliance_violations": compliance_violations,
            "escalations": escalations,
            "requires_human_approval": requires_human_approval,
            "allow_simulated_submission": allow_simulated_submission,
            "authenticity_policy_enforced": True,
            "simulation_disclosure_enforced": True,
        }
        state.compliance_report = report

        return AgentMessage(
            sender=self.name,
            recipient="MainOrchestrator",
            message_type="COMPLIANCE_REPORT",
            payload=report,
        )
