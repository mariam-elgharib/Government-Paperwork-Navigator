"""Tool 3: Image OCR document reader with honest engine/fallback reporting."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image
from pydantic import BaseModel, Field

from egypt_navigator.tools.base import BaseTool
from egypt_navigator.tools.pdf_extractor import extract_structured_fields
from egypt_navigator.tools.sandbox import validate_sandboxed_file_path


class OCRToolInput(BaseModel):
    file_path: str = Field(..., min_length=1)
    language: str = Field(default="eng+ara")


class OCRDocumentReaderTool(BaseTool[OCRToolInput]):
    name = "ocr_document_reader"
    description = (
        "Inspects an uploaded scanned image (PNG/JPG/TIFF), invokes Tesseract OCR if "
        "installed locally, reads embedded PNG text chunks when present, extracts "
        "structured fields, and honestly reports OCR confidence/engine limitations."
    )
    input_model = OCRToolInput

    def _run(self, params: OCRToolInput) -> dict[str, Any]:
        path = validate_sandboxed_file_path(params.file_path)
        if not path.exists() or not path.is_file():
            raise ValueError(f"Image file not found: {params.file_path}")

        with Image.open(path) as img:
            width, height = img.size
            fmt = img.format or path.suffix.upper().lstrip(".")
            mode = img.mode
            embedded_text = ""
            if hasattr(img, "info") and isinstance(img.info, dict):
                for key in ("ocr_text", "DocumentText", "Description", "Comment"):
                    if key in img.info and isinstance(img.info[key], str):
                        embedded_text += img.info[key] + "\n"

        tesseract_bin = shutil.which("tesseract")
        ocr_engine = "none"
        raw_text = ""
        warnings: list[str] = []

        if tesseract_bin:
            try:
                proc = subprocess.run(
                    [tesseract_bin, str(path), "stdout", "-l", params.language],
                    capture_output=True,
                    text=True,
                    timeout=12,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    raw_text = proc.stdout.strip()
                    ocr_engine = "tesseract"
            except Exception as exc:
                warnings.append(f"Tesseract invocation failed: {exc}")

        if not raw_text and embedded_text.strip():
            raw_text = embedded_text.strip()
            ocr_engine = "embedded_image_metadata"
            warnings.append(
                "Tesseract OCR binary not installed locally; extracted embedded text "
                "metadata from synthetic/digital image."
            )
        elif not raw_text:
            ocr_engine = "unavailable"
            warnings.append(
                "No local OCR engine (Tesseract) is installed and image contains no "
                "embedded text metadata. Please upload a searchable PDF or install Tesseract."
            )

        quality_ok = width >= 400 and height >= 300
        if not quality_ok:
            warnings.append(
                f"Low image resolution ({width}x{height}); scan legibility may be insufficient."
            )

        extracted = extract_structured_fields(raw_text) if raw_text else {}
        return {
            "file_path": str(path),
            "filename": path.name,
            "image_format": fmt,
            "dimensions": {"width": width, "height": height, "mode": mode},
            "legibility_check_passed": quality_ok,
            "ocr_engine_used": ocr_engine,
            "raw_text": raw_text,
            "extracted_fields": extracted,
            "is_synthetic": bool(extracted.get("is_synthetic_watermarked", False)),
            "warnings": warnings,
            "authenticity_note": (
                "OCR inspection checks legibility and extracted fields only; it CANNOT "
                "certify legal authenticity or genuine government seals."
            ),
        }
