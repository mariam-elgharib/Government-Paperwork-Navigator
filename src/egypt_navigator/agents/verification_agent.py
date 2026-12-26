"""C. Document Verification Agent: Extraction, completeness, consistency, non-authenticity."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any

from egypt_navigator.agents.protocol import AgentMessage, SharedWorkflowState
from egypt_navigator.db.models import UploadedDocument
from egypt_navigator.db.session import DatabaseManager
from egypt_navigator.memory.manager import MemoryManager
from egypt_navigator.observability import (
    AGENT_DURATION,
    AGENT_EXECUTIONS_TOTAL,
    log_structured,
    traced_span,
)
from egypt_navigator.tools.registry import ToolRegistry
from egypt_navigator.tools.requirement_checker import AUTHENTICITY_DISCLAIMER

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tiff", ".bmp", ".webp"}


class DocumentVerificationAgent:
    """Extracts fields from uploaded documents and verifies completeness & consistency."""

    name = "DocumentVerificationAgent"

    def __init__(
        self,
        tools: ToolRegistry,
        db: DatabaseManager,
        memory: MemoryManager,
    ) -> None:
        self.tools = tools
        self.db = db
        self.memory = memory

    def run(self, state: SharedWorkflowState) -> AgentMessage:
        t0 = time.perf_counter()
        with traced_span(
            "agent.DocumentVerificationAgent",
            {
                "agent.name": self.name,
                "documents.uploaded_count": len(state.uploaded_file_paths),
                "prompt.version": state.prompt_version,
            },
        ) as span:
            msg = self._run_impl(state)
            elapsed = max(0.0, time.perf_counter() - t0)
            has_errs = bool(state.verification_report.get("extraction_errors"))
            AGENT_EXECUTIONS_TOTAL.labels(
                agent=self.name,
                status="error" if has_errs else "ok",
                prompt_version=state.prompt_version,
            ).inc()
            AGENT_DURATION.labels(agent=self.name).observe(elapsed)
            span.set_attribute("documents.processed", state.verification_report.get("documents_processed", 0))
            span.set_attribute("documents.extraction_errors", len(state.verification_report.get("extraction_errors", [])))
            span.set_attribute("documents.authenticity_verified", False)
            log_structured(
                component=self.name,
                event="AGENT_COMPLETED",
                level="WARNING" if has_errs else "INFO",
                run_id=state.run_id,
                docs_processed=state.verification_report.get("documents_processed", 0),
                extraction_errors=len(state.verification_report.get("extraction_errors", [])),
                missing_docs_count=len(state.verification_report.get("missing_documents", [])),
                duration_ms=round(elapsed * 1000, 2),
            )
            return msg

    def _run_impl(self, state: SharedWorkflowState) -> AgentMessage:
        extracted_docs: list[dict[str, Any]] = []
        raw_texts_for_security: list[dict[str, str]] = []
        extraction_errors: list[dict[str, Any]] = []

        for item in state.uploaded_file_paths:
            fpath = item["file_path"]
            doc_type = item.get("doc_type", "unknown")
            suffix = Path(fpath).suffix.lower()

            tool_name = (
                "ocr_document_reader"
                if suffix in IMAGE_SUFFIXES
                else "pdf_document_extractor"
            )
            res = self.tools.call(tool_name, {"file_path": fpath})
            if not res.ok:
                extraction_errors.append(
                    {
                        "file_path": fpath,
                        "doc_type": doc_type,
                        "error": res.error.model_dump() if res.error else {"message": "extraction failed"},
                    }
                )
                continue

            data = res.data
            extracted_fields = data.get("extracted_fields", {})
            raw_text = data.get("raw_text", "")
            is_synthetic = bool(data.get("is_synthetic", False))

            extracted_docs.append(
                {
                    "doc_type": doc_type,
                    "filename": data.get("filename", Path(fpath).name),
                    "file_path": fpath,
                    "tool_used": tool_name,
                    "extracted_fields": extracted_fields,
                    "is_synthetic": is_synthetic,
                    "warnings": data.get("warnings", []),
                }
            )
            raw_texts_for_security.append(
                {
                    "filename": data.get("filename", Path(fpath).name),
                    "doc_type": doc_type,
                    "raw_text": raw_text,
                }
            )

        # Validate completeness and cross-document consistency
        check_res = self.tools.call(
            "document_requirement_checker",
            {
                "legal_form": state.profile.legal_form,
                "has_physical_shop": state.profile.has_physical_shop,
                "has_foreign_founders": state.profile.has_foreign_founders,
                "uses_agent_poa": state.profile.uses_agent_poa,
                "agent_is_also_partner": state.profile.agent_is_also_partner,
                "activity_type": state.profile.activity_type,
                "documents": [
                    {
                        "doc_type": d["doc_type"],
                        "filename": d["filename"],
                        "extracted_fields": d["extracted_fields"],
                        "is_synthetic": d["is_synthetic"],
                    }
                    for d in extracted_docs
                ],
            },
        )
        check_data = check_res.data if check_res.ok else {
            "missing_documents": [],
            "per_document_checks": [],
            "cross_document_inconsistencies": [],
            "overall_completeness_passed": False,
            "authenticity_verified": False,
            "authenticity_disclaimer": AUTHENTICITY_DISCLAIMER,
        }

        checks_by_filename = {
            c["filename"]: c for c in check_data.get("per_document_checks", [])
        }

        # Persist uploaded document records & memory entries in PostgreSQL
        with self.db.session() as session:
            for d in extracted_docs:
                chk = checks_by_filename.get(d["filename"], {})
                status = "COMPLETE" if chk.get("complete") else "INCOMPLETE"
                rec = UploadedDocument(
                    user_id=state.user_id,
                    case_id=state.case_id,
                    filename=d["filename"],
                    file_path=d["file_path"],
                    doc_type=d["doc_type"],
                    is_synthetic=d["is_synthetic"],
                    extracted_fields=d["extracted_fields"],
                    raw_text_excerpt=next(
                        (t["raw_text"][:500] for t in raw_texts_for_security if t["filename"] == d["filename"]),
                        "",
                    ),
                    missing_fields=chk.get("missing_fields", []),
                    inconsistencies=check_data.get("cross_document_inconsistencies", []),
                    verification_status=status,
                    authenticity_disclaimer=AUTHENTICITY_DISCLAIMER,
                )
                session.add(rec)

                self.memory.write(
                    user_id=state.user_id,
                    case_id=state.case_id,
                    category="document_meta",
                    content=(
                        f"Uploaded {d['doc_type']} ('{d['filename']}', synthetic={d['is_synthetic']}): "
                        f"status={status}, missing_fields={chk.get('missing_fields', [])}"
                    ),
                    structured_data={
                        "doc_type": d["doc_type"],
                        "filename": d["filename"],
                        "is_synthetic": d["is_synthetic"],
                        "missing_fields": chk.get("missing_fields", []),
                    },
                    confidence=0.9,
                    verification_status="PARTIALLY_VERIFIED",
                )

        # Build verification report
        report = {
            "documents_processed": len(extracted_docs),
            "extracted_documents": extracted_docs,
            "raw_texts_for_security": raw_texts_for_security,
            "missing_documents": check_data.get("missing_documents", []),
            "per_document_checks": check_data.get("per_document_checks", []),
            "cross_document_inconsistencies": check_data.get(
                "cross_document_inconsistencies", []
            ),
            "overall_completeness_passed": bool(
                check_data.get("overall_completeness_passed", False)
            ),
            "authenticity_verified": False,
            "authenticity_disclaimer": AUTHENTICITY_DISCLAIMER,
            "extraction_errors": extraction_errors,
        }
        state.verification_report = report

        return AgentMessage(
            sender=self.name,
            recipient="ComplianceSecurityAgent",
            message_type="VERIFICATION_REPORT",
            payload={
                "documents_processed": report["documents_processed"],
                "missing_documents": report["missing_documents"],
                "cross_document_inconsistencies": report["cross_document_inconsistencies"],
                "overall_completeness_passed": report["overall_completeness_passed"],
                "authenticity_verified": False,
            },
        )
