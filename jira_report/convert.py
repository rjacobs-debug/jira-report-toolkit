"""Convert summary markdown to PDF and Word formats."""

from __future__ import annotations

from pathlib import Path

from jira_report.md_docx import md_to_docx
from jira_report.md_pdf import md_to_pdf


def publish_formats(md_path: Path, formats: set[str]) -> dict[str, Path]:
    """Generate requested output formats alongside the markdown file."""
    outputs: dict[str, Path] = {"md": md_path}

    if "pdf" in formats:
        pdf_path = md_path.with_suffix(".pdf")
        md_to_pdf(md_path, pdf_path)
        outputs["pdf"] = pdf_path
        print(f"  PDF:  {pdf_path}")

    if "docx" in formats:
        docx_path = md_path.with_suffix(".docx")
        md_to_docx(md_path, docx_path)
        outputs["docx"] = docx_path
        print(f"  DOCX: {docx_path}")

    return outputs
