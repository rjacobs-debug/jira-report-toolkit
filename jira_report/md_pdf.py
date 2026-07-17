#!/usr/bin/env python3
"""Convert jira_issue_summary_leadership.md to a styled PDF using ReportLab."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ACCENT = colors.HexColor("#2563eb")
HEADING2 = colors.HexColor("#1e3a5f")
HEADING3 = colors.HexColor("#334155")
TABLE_HEADER_BG = colors.HexColor("#f1f5f9")
TABLE_ALT_BG = colors.HexColor("#f8fafc")
BORDER = colors.HexColor("#cbd5e1")
LIGHT_BORDER = colors.HexColor("#e2e8f0")


def escape_xml(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def inline_markup(text: str) -> str:
    text = escape_xml(text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"`(.+?)`", r'<font face="Courier">\1</font>', text)
    return text


def parse_table(lines: list[str]) -> tuple[list[list[str]], int]:
    rows: list[list[str]] = []
    i = 0
    while i < len(lines) and lines[i].strip().startswith("|"):
        row = [cell.strip() for cell in lines[i].strip().strip("|").split("|")]
        if not all(set(cell) <= {"-", ":", " "} for cell in row):
            rows.append(row)
        i += 1
    return rows, i


def build_styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "Title",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=20,
            leading=24,
            textColor=colors.HexColor("#111111"),
            spaceAfter=10,
        ),
        "meta": ParagraphStyle(
            "Meta",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=10,
            leading=14,
            textColor=colors.HexColor("#374151"),
            spaceAfter=6,
        ),
        "h2": ParagraphStyle(
            "H2",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=18,
            textColor=HEADING2,
            spaceBefore=16,
            spaceAfter=8,
        ),
        "h3": ParagraphStyle(
            "H3",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=11.5,
            leading=15,
            textColor=HEADING3,
            spaceBefore=12,
            spaceAfter=6,
        ),
        "body": ParagraphStyle(
            "Body",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=10.5,
            leading=15,
            textColor=colors.HexColor("#1a1a1a"),
            spaceAfter=8,
        ),
        "bullet": ParagraphStyle(
            "Bullet",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=10.5,
            leading=15,
            leftIndent=18,
            bulletIndent=6,
            spaceAfter=4,
        ),
        "numbered": ParagraphStyle(
            "Numbered",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=10.5,
            leading=15,
            leftIndent=18,
            spaceAfter=4,
        ),
        "footer": ParagraphStyle(
            "Footer",
            parent=base["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=9.5,
            leading=13,
            textColor=colors.HexColor("#475569"),
            spaceBefore=12,
        ),
        "table_cell": ParagraphStyle(
            "TableCell",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9.5,
            leading=12,
        ),
        "table_header": ParagraphStyle(
            "TableHeader",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9.5,
            leading=12,
            textColor=HEADING2,
        ),
    }


def make_table(rows: list[list[str]], styles: dict[str, ParagraphStyle]) -> Table:
    if not rows:
        return Table([[]])

    header = rows[0]
    data_rows = rows[1:]
    col_count = len(header)
    col_width = (6.5 * inch) / col_count

    table_data: list[list[Paragraph]] = []
    table_data.append(
        [Paragraph(inline_markup(cell), styles["table_header"]) for cell in header]
    )
    for row in data_rows:
        padded = row + [""] * (col_count - len(row))
        table_data.append(
            [Paragraph(inline_markup(cell), styles["table_cell"]) for cell in padded[:col_count]]
        )

    table = Table(table_data, colWidths=[col_width] * col_count, repeatRows=1)
    style_commands = [
        ("BACKGROUND", (0, 0), (-1, 0), TABLE_HEADER_BG),
        ("TEXTCOLOR", (0, 0), (-1, 0), HEADING2),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.5, LIGHT_BORDER),
        ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    for i in range(1, len(table_data)):
        if i % 2 == 0:
            style_commands.append(("BACKGROUND", (0, i), (-1, i), TABLE_ALT_BG))
    table.setStyle(TableStyle(style_commands))
    return table


def md_to_pdf(md_path: Path, pdf_path: Path) -> None:
    styles = build_styles()
    story: list = []

    lines = md_path.read_text(encoding="utf-8").splitlines()
    i = 0
    numbered_counter = 0

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        if stripped == "---":
            story.append(Spacer(1, 4))
            story.append(HRFlowable(width="100%", thickness=0.5, color=BORDER, spaceBefore=4, spaceAfter=10))
            numbered_counter = 0
            i += 1
            continue

        if stripped.startswith("# "):
            story.append(Paragraph(inline_markup(stripped[2:]), styles["title"]))
            story.append(HRFlowable(width="100%", thickness=2, color=ACCENT, spaceBefore=0, spaceAfter=12))
            i += 1
            continue

        if stripped.startswith("## "):
            story.append(Paragraph(inline_markup(stripped[3:]), styles["h2"]))
            numbered_counter = 0
            i += 1
            continue

        if stripped.startswith("### "):
            story.append(Paragraph(inline_markup(stripped[4:]), styles["h3"]))
            i += 1
            continue

        if stripped.startswith("|"):
            rows, consumed = parse_table(lines[i:])
            if rows:
                story.append(make_table(rows, styles))
                story.append(Spacer(1, 6))
            i += max(consumed, 1)
            continue

        if re.match(r"^\d+\.\s", stripped):
            numbered_counter += 1
            text = re.sub(r"^\d+\.\s", "", stripped)
            story.append(
                Paragraph(f"{numbered_counter}. {inline_markup(text)}", styles["numbered"])
            )
            i += 1
            continue

        if stripped.startswith("- "):
            story.append(
                Paragraph(f"• {inline_markup(stripped[2:])}", styles["bullet"])
            )
            i += 1
            continue

        if stripped.startswith("*") and stripped.endswith("*") and not stripped.startswith("**"):
            story.append(Paragraph(inline_markup(stripped.strip("*")), styles["footer"]))
            i += 1
            continue

        story.append(Paragraph(inline_markup(stripped), styles["body"]))
        i += 1

    doc = SimpleDocTemplate(
        str(pdf_path),
        pagesize=letter,
        leftMargin=0.85 * inch,
        rightMargin=0.85 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.85 * inch,
        title="RWJ New Brunswick Jira Issue Summary",
        author="Get Well Network",
    )

    def add_page_number(canvas, doc_obj):  # noqa: ANN001
        canvas.saveState()
        canvas.setFont("Helvetica", 9)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawCentredString(letter[0] / 2, 0.5 * inch, str(canvas.getPageNumber()))
        canvas.restoreState()

    doc.build(story, onFirstPage=add_page_number, onLaterPages=add_page_number)


def main() -> None:
    md_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("jira_issue_summary_leadership.md")
    pdf_path = Path(sys.argv[2]) if len(sys.argv) > 2 else md_path.with_suffix(".pdf")
    md_to_pdf(md_path, pdf_path)
    print(f"Created: {pdf_path.resolve()}")
    print(f"Size: {pdf_path.stat().st_size:,} bytes")


if __name__ == "__main__":
    main()
