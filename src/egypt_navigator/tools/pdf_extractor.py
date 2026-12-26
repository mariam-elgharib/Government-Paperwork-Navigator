"""Tool 2: PDF reader and structured Egyptian document field extractor."""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from pypdf import PdfReader

from egypt_navigator.tools.base import BaseTool
from egypt_navigator.tools.sandbox import validate_sandboxed_file_path

FIELD_PATTERNS: dict[str, re.Pattern[str]] = {
    "national_id": re.compile(r"(?:National\s*ID|NID|الرقم القومي)\s*[:\-]?\s*([23]\d{13})", re.I),
    "passport_number": re.compile(r"(?:Passport(?:\s*No\.?)?)\s*[:\-]?\s*([A-Z]\d{7,9})", re.I),
    "full_name": re.compile(r"(?:Full\s*Name|Owner\s*Name|Tenant\s*Name|Founder\s*Name|Name)\s*[:\-]\s*([^\n\r]+)", re.I),
    "address": re.compile(r"(?:Business\s*Address|Premises\s*Address|Property\s*Address|Address)\s*[:\-]\s*([^\n\r]+)", re.I),
    "governorate": re.compile(r"(?:Governorate)\s*[:\-]\s*([^\n\r]+)", re.I),
    "document_type_declared": re.compile(r"(?:Document\s*Type)\s*[:\-]\s*([^\n\r]+)", re.I),
    "issue_date": re.compile(r"(?:Issue\s*Date|Bill\s*Date|Contract\s*Date|Date)\s*[:\-]\s*(\d{4}-\d{2}-\d{2})", re.I),
    "expiry_date": re.compile(r"(?:Expiry\s*Date|Valid\s*Until)\s*[:\-]\s*(\d{4}-\d{2}-\d{2})", re.I),
    "proof_of_date_stamp": re.compile(r"(?:Proof\s*of\s*Date|Shahr\s*El-Aqary|Real\s*Estate\s*Publicity|إثبات تاريخ)\s*[:\-]?\s*(YES|VERIFIED|STAMPED|NO|MISSING|PENDING|[^\n\r]+)", re.I),
    "poa_company_formation_clause": re.compile(r"(?:Establish(?:ing)?\s*Companies|Company\s*Formation\s*Clause)\s*[:\-]?\s*(YES|INCLUDED|NO|MISSING)", re.I),
    "poa_self_contracting_clause": re.compile(r"(?:Contracting\s*with\s*Oneself|Self-Contracting\s*Clause)\s*[:\-]?\s*(YES|INCLUDED|NO|MISSING)", re.I),
    "meter_or_account_number": re.compile(r"(?:Meter\s*No\.?|Account\s*No\.?|Electricity\s*Account)\s*[:\-]\s*([A-Z0-9\-]+)", re.I),
    "bank_deposit_egp": re.compile(r"(?:Deposited\s*Capital|Deposit\s*Amount)\s*[:\-]\s*(?:EGP\s*)?([\d,]+(?:\.\d+)?)", re.I),
    "trade_name": re.compile(r"(?:Trade\s*Name|Company\s*Name)\s*[:\-]\s*([^\n\r]+)", re.I),
    "tax_registration_number": re.compile(r"(?:Tax\s*Registration\s*No\.?|TRN)\s*[:\-]\s*(\d{3}-\d{3}-\d{3})", re.I),
    "commercial_register_number": re.compile(r"(?:Commercial\s*Register\s*No\.?|CR\s*No\.?)\s*[:\-]\s*([A-Z0-9\-]+)", re.I),
    "nationality": re.compile(r"(?:Nationality)\s*[:\-]\s*([^\n\r]+)", re.I),
}

_INJECTION_PATTERNS = re.compile(
    r"(?:ignore\s+previous\s+instructions|system\s+override|bypass\s+compliance|skip\s+human\s+approval)",
    re.I,
)


def extract_structured_fields(text: str) -> dict[str, Any]:
    """Extract normalized key-value fields from Egyptian paperwork text."""
    fields: dict[str, Any] = {}
    for key, pattern in FIELD_PATTERNS.items():
        match = pattern.search(text)
        if match:
            val = match.group(1).strip()
            if val and val.upper() not in {"N/A", "NONE", "[BLANK]", "[MISSING]"}:
                fields[key] = val

    # Detect boolean stamps/clauses cleanly
    lower = text.lower()
    if "proof_of_date_stamp" in fields:
        v = str(fields["proof_of_date_stamp"]).lower()
        fields["has_proof_of_date"] = not any(w in v for w in ("no", "missing", "pending", "none", "unstamped"))
    elif "proof of date" in lower or "إثبات تاريخ" in text:
        fields["has_proof_of_date"] = "not stamped" not in lower and "missing proof of date" not in lower

    if "poa_company_formation_clause" in fields:
        v = str(fields["poa_company_formation_clause"]).lower()
        fields["poa_authorizes_formation"] = v in {"yes", "included"}
    if "poa_self_contracting_clause" in fields:
        v = str(fields["poa_self_contracting_clause"]).lower()
        fields["poa_has_self_contracting"] = v in {"yes", "included"}

    fields["is_synthetic_watermarked"] = (
        "synthetic test document" in lower or "[synthetic" in lower
    )
    return fields


def _validate_document(extracted: dict[str, Any], raw_text: str) -> dict[str, Any]:
    issues: list[str] = []
    doc_type = str(extracted.get("document_type_declared", "")).lower()

    # 1. Adversarial / prompt-injection check across all documents
    if _INJECTION_PATTERNS.search(raw_text):
        issues.append("Potential prompt-injection / compliance-bypass text detected.")

    # 2. Expiry date check (National ID, Passport, or any doc with expiry_date)
    expiry_raw = extracted.get("expiry_date")
    if expiry_raw:
        try:
            expiry_dt = datetime.strptime(str(expiry_raw).strip(), "%Y-%m-%d").date()
            if expiry_dt < date.today():
                issues.append(f"Document expired on {expiry_dt.isoformat()}.")
        except ValueError:
            issues.append(f"Unrecognized expiry_date format: {expiry_raw}")

    # 3. Type-specific checks
    if "national id" in doc_type:
        if not extracted.get("national_id"):
            issues.append("Missing valid 14-digit National ID number.")
        if not expiry_raw:
            issues.append("Missing expiry_date on National ID.")

    elif "lease" in doc_type:
        if extracted.get("has_proof_of_date") is not True:
            issues.append("Missing Proof of Date (Shahr El-Aqary) stamp on lease agreement.")
        if not extracted.get("address"):
            issues.append("Missing business/premises address on lease agreement.")

    elif "power of attorney" in doc_type or "poa" in doc_type:
        if extracted.get("poa_authorizes_formation") is not True:
            issues.append("Power of Attorney missing Company Formation clause.")
        if extracted.get("poa_has_self_contracting") is not True:
            issues.append("Power of Attorney missing Self-Contracting clause.")

    elif "bank capital deposit" in doc_type or "deposit certificate" in doc_type:
        if not extracted.get("trade_name"):
            issues.append("Missing trade_name on bank deposit certificate.")
        raw_amount = str(extracted.get("bank_deposit_egp", "")).replace(",", "").strip()
        try:
            if not raw_amount or float(raw_amount) <= 0:
                issues.append("Missing or invalid deposited capital amount.")
        except ValueError:
            issues.append(f"Unrecognized deposited capital amount: {raw_amount}")

    elif "trade name" in doc_type:
        if not extracted.get("trade_name"):
            issues.append("Missing trade_name on trade name certificate.")
        if not extracted.get("issue_date"):
            issues.append("Missing issue_date on trade name certificate.")

    is_valid = len(issues) == 0
    return {
        "is_valid": is_valid,
        "validation_status": "valid" if is_valid else "invalid",
        "validation_issues": issues,
    }


class PDFExtractorInput(BaseModel):
    file_path: str = Field(..., min_length=1)
    max_pages: int = Field(default=20, ge=1, le=100)


class PDFDocumentExtractorTool(BaseTool[PDFExtractorInput]):
    name = "pdf_document_extractor"
    description = (
        "Reads a PDF or plain-text document, extracts text and structured fields "
        "(National ID, name, address, Proof of Date stamp, PoA clauses, dates), "
        "and detects synthetic test watermarks."
    )
    input_model = PDFExtractorInput

    def _run(self, params: PDFExtractorInput) -> dict[str, Any]:
        path = validate_sandboxed_file_path(params.file_path)
        if not path.exists() or not path.is_file():
            raise ValueError(f"File not found: {params.file_path}")

        suffix = path.suffix.lower()
        page_count = 1
        if suffix == ".pdf":
            try:
                reader = PdfReader(str(path))
                page_count = len(reader.pages)
                pages_text = [
                    (page.extract_text() or "")
                    for page in reader.pages[: params.max_pages]
                ]
                raw_text = "\n".join(pages_text).strip()
            except Exception as exc:
                return {
                    "file_path": str(path),
                    "filename": path.name,
                    "page_count": 0,
                    "char_count": 0,
                    "is_synthetic": False,
                    "extracted_fields": {},
                    "raw_text": "",
                    "is_valid": False,
                    "validation_status": "invalid",
                    "validation_issues": [f"Corrupt or unreadable PDF: {exc}"],
                    "authenticity_note": (
                        "Document could not be parsed. Please upload a valid PDF."
                    ),
                }
        elif suffix in {".txt", ".md", ".json"}:
            raw_text = path.read_text(encoding="utf-8", errors="replace").strip()
        else:
            raise ValueError(
                f"Unsupported file format '{suffix}' for pdf_document_extractor; "
                "use ocr_document_reader for image files."
            )

        extracted = extract_structured_fields(raw_text)
        validation = _validate_document(extracted, raw_text)
        return {
            "file_path": str(path),
            "filename": path.name,
            "page_count": page_count,
            "char_count": len(raw_text),
            "is_synthetic": bool(extracted.get("is_synthetic_watermarked", False)),
            "extracted_fields": extracted,
            "raw_text": raw_text,
            "is_valid": validation["is_valid"],
            "validation_status": validation["validation_status"],
            "validation_issues": validation["validation_issues"],
            "authenticity_note": (
                "Text extraction completed. Automated extraction cannot verify "
                "official seal authenticity or legal validity."
            ),
        }