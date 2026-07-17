#!/usr/bin/env python3
"""Convert jira_issue_summary_leadership.md to an editable Word (.docx) document."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_LINE_SPACING
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.shared import Inches, Pt, RGBColor


def parse_table(lines: list[str]) -> tuple[list[list[str]], int]:
    rows: list[list[str]] = []
    i = 0
    while i < len(lines) and lines[i].strip().startswith("|"):
        row = [cell.strip() for cell in lines[i].strip().strip("|").split("|")]
        if not all(set(cell) <= {"-", ":", " "} for cell in row):
            rows.append(row)
        i += 1
    return rows, i


def add_formatted_text(paragraph, text: str) -> None:
    """Add text with **bold** and `code` inline markup."""
    pattern = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")
    pos = 0
    for match in pattern.finditer(text):
        if match.start() > pos:
            paragraph.add_run(text[pos : match.start()])
        token = match.group(0)
        if token.startswith("**"):
            run = paragraph.add_run(token[2:-2])
            run.bold = True
        else:
            run = paragraph.add_run(token[1:-1])
            run.font.name = "Courier New"
            run.font.size = Pt(10)
        pos = match.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])


def set_cell_shading(cell, fill: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), fill)
    cell._tc.get_or_add_tcPr().append(shading)


def add_table(doc: Document, rows: list[list[str]]) -> None:
    if not rows:
        return

    header = rows[0]
    col_count = len(header)
    table = doc.add_table(rows=1, cols=col_count)
    table.style = "Table Grid"

    for j, cell_text in enumerate(header):
        cell = table.rows[0].cells[j]
        cell.text = ""
        p = cell.paragraphs[0]
        run = p.add_run(cell_text)
        run.bold = True
        set_cell_shading(cell, "F1F5F9")

    for row in rows[1:]:
        cells = table.add_row().cells
        padded = row + [""] * (col_count - len(row))
        for j, cell_text in enumerate(padded[:col_count]):
            cell = cells[j]
            cell.text = ""
            add_formatted_text(cell.paragraphs[0], cell_text)
            if len(table.rows) % 2 == 0:
                set_cell_shading(cell, "F8FAFC")

    doc.add_paragraph()


def md_to_docx(md_path: Path, docx_path: Path) -> None:
    doc = Document()

    section = doc.sections[0]
    section.top_margin = Inches(0.85)
    section.bottom_margin = Inches(0.85)
    section.left_margin = Inches(0.9)
    section.right_margin = Inches(0.9)

    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    style.paragraph_format.line_spacing_rule = WD_LINE_SPACING.MULTIPLE
    style.paragraph_format.line_spacing = 1.15

    for level, size in [(1, 20), (2, 14), (3, 12)]:
        heading = doc.styles[f"Heading {level}"]
        heading.font.name = "Calibri"
        heading.font.bold = True
        heading.font.size = Pt(size)
        if level == 1:
            heading.font.color.rgb = RGBColor(0x11, 0x11, 0x11)
        elif level == 2:
            heading.font.color.rgb = RGBColor(0x1E, 0x3A, 0x5F)
        else:
            heading.font.color.rgb = RGBColor(0x33, 0x41, 0x55)

    lines = md_path.read_text(encoding="utf-8").splitlines()
    i = 0

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        if stripped == "---":
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(10)
            i += 1
            continue

        if stripped.startswith("# "):
            doc.add_heading(stripped[2:], level=1)
            i += 1
            continue

        if stripped.startswith("## "):
            doc.add_heading(stripped[3:], level=2)
            i += 1
            continue

        if stripped.startswith("### "):
            doc.add_heading(stripped[4:], level=3)
            i += 1
            continue

        if stripped.startswith("|"):
            rows, consumed = parse_table(lines[i:])
            if rows:
                add_table(doc, rows)
            i += max(consumed, 1)
            continue

        if re.match(r"^\d+\.\s", stripped):
            text = re.sub(r"^\d+\.\s", "", stripped)
            p = doc.add_paragraph(style="List Number")
            add_formatted_text(p, text)
            i += 1
            continue

        if stripped.startswith("- "):
            p = doc.add_paragraph(style="List Bullet")
            add_formatted_text(p, stripped[2:])
            i += 1
            continue

        if stripped.startswith("*") and stripped.endswith("*") and not stripped.startswith("**"):
            p = doc.add_paragraph()
            run = p.add_run(stripped.strip("*"))
            run.italic = True
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor(0x47, 0x55, 0x69)
            i += 1
            continue

        p = doc.add_paragraph()
        add_formatted_text(p, stripped)
        i += 1

    doc.save(str(docx_path))


def main() -> None:
    md_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("jira_issue_summary_leadership.md")
    docx_path = Path(sys.argv[2]) if len(sys.argv) > 2 else md_path.with_suffix(".docx")
    md_to_docx(md_path, docx_path)
    print(f"Created: {docx_path.resolve()}")
    print(f"Size: {docx_path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
