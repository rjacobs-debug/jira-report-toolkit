"""Generate professional BiWeekly Support Brief DOCX documents."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from jira_report.brief_analyze import BriefAnalysis, HeadlinerSpec, MetricRow, Recommendation, RedAccountSummary
from jira_report.brief_profile import BriefProfile, ServicingMetric

NAVY = RGBColor(0x1E, 0x3A, 0x5F)
TEAL = RGBColor(0x0F, 0x76, 0x6E)
SLATE = RGBColor(0x33, 0x41, 0x55)
MUTED = RGBColor(0x64, 0x74, 0x8B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


def set_cell_shading(cell, fill: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), fill)
    cell._tc.get_or_add_tcPr().append(shading)


def add_horizontal_rule(doc: Document) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(10)
    p_pr = p._p.get_or_add_pPr()
    p_bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "CBD5E1")
    p_bdr.append(bottom)
    p_pr.append(p_bdr)


def add_section_banner(doc: Document, label: str, title: str) -> None:
    banner = doc.add_paragraph()
    banner.paragraph_format.space_before = Pt(18)
    banner.paragraph_format.space_after = Pt(4)
    run = banner.add_run(label.upper())
    run.bold = True
    run.font.size = Pt(9)
    run.font.color.rgb = TEAL
    run.font.name = "Calibri"

    heading = doc.add_heading(title, level=1)
    for run in heading.runs:
        run.font.color.rgb = NAVY
        run.font.size = Pt(22)


def add_footer(doc: Document, text: str) -> None:
    section = doc.sections[0]
    footer = section.footer
    paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.clear()
    run = paragraph.add_run(text)
    run.font.size = Pt(8)
    run.font.color.rgb = MUTED


def add_cover_page(doc: Document, profile: BriefProfile) -> None:
    for _ in range(4):
        doc.add_paragraph()

    eyebrow = doc.add_paragraph()
    eyebrow.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = eyebrow.add_run("SUPPORT LEADERSHIP")
    run.bold = True
    run.font.size = Pt(11)
    run.font.color.rgb = TEAL
    run.font.name = "Calibri"

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run(profile.title)
    run.bold = True
    run.font.size = Pt(30)
    run.font.color.rgb = NAVY
    run.font.name = "Calibri"

    period = doc.add_paragraph()
    period.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = period.add_run(profile.period_display())
    run.font.size = Pt(16)
    run.font.color.rgb = SLATE
    run.font.name = "Calibri"

    doc.add_paragraph()
    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = subtitle.add_run(
        "A leadership-ready view of product health, red accounts, and the most important "
        "support headliners for the current period."
    )
    run.font.size = Pt(11)
    run.font.color.rgb = MUTED
    run.font.name = "Calibri"

    doc.add_page_break()


def add_overview(doc: Document, profile: BriefProfile, analysis: BriefAnalysis) -> None:
    add_section_banner(doc, "Overview", "Table of Contents")

    intro = doc.add_paragraph()
    run = intro.add_run(
        "This document provides an overview of product and technical infrastructure health "
        "while helping Support Leadership identify opportunities to improve client technical "
        "health and product supportability."
    )
    run.font.size = Pt(11)
    run.font.color.rgb = SLATE

    doc.add_paragraph()
    sections = [
        "01  Product Performance",
        "02  Red Accounts",
        "03  Weekly Headliners & Trends",
        "04  Recommendations & Churn Prevention",
    ]
    if profile.include_servicing:
        sections.insert(0, "01  Servicing Performance")
        sections = [f"{idx + 1:02d}  {text.split('  ', 1)[1]}" for idx, text in enumerate(sections)]

    for item in sections:
        p = doc.add_paragraph(style="List Bullet")
        run = p.add_run(item)
        run.bold = True
        run.font.color.rgb = NAVY

    doc.add_paragraph()
    doc.add_heading("Executive Summary", level=2)
    for bullet in analysis.executive_summary:
        p = doc.add_paragraph(style="List Bullet")
        p.add_run(bullet)

    if profile.description:
        doc.add_paragraph()
        p = doc.add_paragraph()
        run = p.add_run(profile.description)
        run.italic = True
        run.font.color.rgb = MUTED

    doc.add_page_break()


def add_metric_cards(doc: Document, metrics: list[MetricRow], limit: int = 3) -> None:
    if not metrics:
        return

    table = doc.add_table(rows=1, cols=min(limit, len(metrics)))
    table.autofit = True
    for idx, metric in enumerate(metrics[:limit]):
        cell = table.rows[0].cells[idx]
        set_cell_shading(cell, "EEF2FF" if idx == 0 else "ECFEFF")
        cell.text = ""
        p1 = cell.paragraphs[0]
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r1 = p1.add_run(f"{metric.current:,}")
        r1.bold = True
        r1.font.size = Pt(24)
        r1.font.color.rgb = NAVY

        p2 = cell.add_paragraph()
        p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r2 = p2.add_run(metric.label)
        r2.font.size = Pt(9)
        r2.font.color.rgb = SLATE

        if metric.delta:
            p3 = cell.add_paragraph()
            p3.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r3 = p3.add_run(metric.delta)
            r3.bold = True
            r3.font.size = Pt(10)
            r3.font.color.rgb = TEAL if metric.delta.startswith("+") or metric.delta == "0" else RGBColor(0xB9, 0x1C, 0x1C)

    doc.add_paragraph()


def add_metrics_table(doc: Document, metrics: list[MetricRow]) -> None:
    if not metrics:
        return

    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    headers = ["Metric", "Current", "Delta"]
    for idx, label in enumerate(headers):
        cell = table.rows[0].cells[idx]
        cell.text = ""
        run = cell.paragraphs[0].add_run(label)
        run.bold = True
        set_cell_shading(cell, "F1F5F9")

    for metric in metrics:
        row = table.add_row().cells
        row[0].text = metric.label
        row[1].text = f"{metric.current:,}"
        row[2].text = metric.delta or "—"

    doc.add_paragraph()


def add_servicing_section(doc: Document, profile: BriefProfile) -> None:
    if not profile.include_servicing or not profile.servicing_metrics:
        return

    add_section_banner(doc, "Servicing", "Servicing Performance")
    intro = doc.add_paragraph()
    intro.add_run(
        "Current-period operational metrics with delta from prior week(s)."
    ).font.color.rgb = MUTED

    card_metrics = []
    for metric in profile.servicing_metrics[:3]:
        try:
            current = int(str(metric.value).replace(",", "").split(".")[0])
        except ValueError:
            current = 0
        card_metrics.append(MetricRow(key="svc", label=metric.label, current=current, delta=metric.delta))
    add_metric_cards(doc, card_metrics, limit=3)

    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    for idx, label in enumerate(["Metric", "Current", "Delta"]):
        cell = table.rows[0].cells[idx]
        cell.text = ""
        run = cell.paragraphs[0].add_run(label)
        run.bold = True
        set_cell_shading(cell, "F1F5F9")

    for metric in profile.servicing_metrics:
        row = table.add_row().cells
        row[0].text = metric.label
        row[1].text = metric.value
        row[2].text = metric.delta or "—"

    if profile.servicing_snapshot:
        doc.add_paragraph()
        snap = doc.add_heading("Support snapshot", level=3)
        for run in snap.runs:
            run.font.color.rgb = NAVY
        p = doc.add_paragraph()
        p.add_run(profile.servicing_snapshot).font.color.rgb = SLATE

    doc.add_page_break()


def add_product_section(doc: Document, analysis: BriefAnalysis) -> None:
    add_section_banner(doc, "Product", "Product Performance")
    intro = doc.add_paragraph()
    intro.add_run(
        "Issue and change-ticket activity with current counts and movement versus the prior period."
    ).font.color.rgb = MUTED

    hero = [m for m in analysis.product_metrics if m.key in {
        "created_issues", "resolved_issues", "unresolved_issues", "total_issues"
    }]
    if not hero:
        hero = analysis.product_metrics[:3]
    add_metric_cards(doc, hero[:3], limit=3)
    add_metrics_table(doc, analysis.product_metrics)

    doc.add_paragraph()
    snap = doc.add_heading("Channel snapshot", level=3)
    for run in snap.runs:
        run.font.color.rgb = NAVY
    p = doc.add_paragraph()
    p.add_run(analysis.product_snapshot).font.color.rgb = SLATE

    if analysis.combined and analysis.combined.theme_counts:
        doc.add_paragraph()
        doc.add_heading("Top Issue Themes", level=3)
        themes = sorted(analysis.combined.theme_counts.items(), key=lambda x: x[1], reverse=True)[:6]
        for name, count in themes:
            bullet = doc.add_paragraph(style="List Bullet")
            bullet.add_run(f"{name}: {count}")

    doc.add_page_break()


def add_red_accounts_section(doc: Document, accounts: list[RedAccountSummary]) -> None:
    add_section_banner(doc, "Accounts", "Red Accounts")
    intro = doc.add_paragraph()
    intro.add_run(
        "High-volume accounts with the most active incident themes during the current period."
    ).font.color.rgb = MUTED

    if not accounts:
        p = doc.add_paragraph()
        p.add_run("No red account activity was configured or detected for this period.").italic = True
        doc.add_page_break()
        return

    for account in accounts:
        header = doc.add_heading(f"{account.code}  VOL {account.volume}", level=2)
        for run in header.runs:
            run.font.color.rgb = NAVY

        if account.delta:
            delta_p = doc.add_paragraph()
            run = delta_p.add_run(f"Δ {account.delta}")
            run.bold = True
            run.font.color.rgb = TEAL

        doc.add_heading("Summary & Comments", level=3)
        doc.add_paragraph(account.narrative)

        if account.top_themes:
            theme_p = doc.add_paragraph()
            theme_text = ", ".join(f"{name} ({count})" for name, count in account.top_themes[:4])
            run = theme_p.add_run(f"Top themes: {theme_text}")
            run.font.size = Pt(10)
            run.font.color.rgb = MUTED

        add_horizontal_rule(doc)

    doc.add_page_break()


def add_headliner_block(doc: Document, headliner: HeadlinerSpec) -> None:
    title = doc.add_heading(headliner.title or "Incident Headliner", level=2)
    for run in title.runs:
        run.font.color.rgb = NAVY

    meta = doc.add_table(rows=3, cols=2)
    meta.style = "Table Grid"
    rows = [
        ("Ticket Number(s)", ", ".join(headliner.tickets) or "—"),
        ("Impacted Clients", headliner.clients or "—"),
        ("Product", headliner.product or "—"),
    ]
    for idx, (label, value) in enumerate(rows):
        meta.rows[idx].cells[0].text = label
        set_cell_shading(meta.rows[idx].cells[0], "F8FAFC")
        meta.rows[idx].cells[1].text = value

    doc.add_paragraph()
    doc.add_heading("Summary & Comments", level=3)
    doc.add_paragraph(headliner.summary or "No narrative provided.")

    if any([headliner.reported_concern, headliner.confirmed_driver, headliner.remediation, headliner.current_state]):
        doc.add_paragraph()
        doc.add_heading("Snapshot", level=3)
        snapshot_rows = [
            ("Reported concern", headliner.reported_concern),
            ("Confirmed driver", headliner.confirmed_driver),
            ("Remediation", headliner.remediation),
            ("Current state", headliner.current_state),
        ]
        for label, value in snapshot_rows:
            if value:
                p = doc.add_paragraph(style="List Bullet")
                run = p.add_run(f"{label}: ")
                run.bold = True
                p.add_run(value)

    add_horizontal_rule(doc)


def add_headliners_section(doc: Document, headliners: list[HeadlinerSpec]) -> None:
    add_section_banner(doc, "Headliners", "Weekly Headliners & Trends")
    intro = doc.add_paragraph()
    intro.add_run(
        "Key cross-functional incidents and investigation narratives that shaped the period."
    ).font.color.rgb = MUTED

    if not headliners:
        p = doc.add_paragraph()
        p.add_run(
            "No headliners were configured. Add headliner JQL sources or manual headliner "
            "entries in your brief profile."
        ).italic = True
        doc.add_page_break()
        return

    for headliner in headliners:
        add_headliner_block(doc, headliner)

    doc.add_page_break()


def add_recommendations_section(doc: Document, recommendations: list[Recommendation]) -> None:
    add_section_banner(doc, "Recommendations", "Churn Prevention & Leadership Actions")
    intro = doc.add_paragraph()
    intro.add_run(
        "Each action below cites counts, themes, or ticket text from this period's Jira data."
    ).font.color.rgb = MUTED

    for index, rec in enumerate(recommendations, start=1):
        p = doc.add_paragraph(style="List Number")
        title_run = p.add_run(f"{rec.title} ")
        title_run.bold = True
        title_run.font.color.rgb = NAVY
        p.add_run(rec.detail)

    doc.add_paragraph()
    closing = doc.add_paragraph()
    run = closing.add_run(
        "Figures and examples are taken directly from the tickets exported for this report."
    )
    run.italic = True
    run.font.color.rgb = MUTED


def build_brief_docx(
    profile: BriefProfile,
    analysis: BriefAnalysis,
    output_path: Path,
) -> Path:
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

    add_footer(doc, f"© 2026 Proprietary Information  |  {profile.period_display()}")
    add_cover_page(doc, profile)
    add_overview(doc, profile, analysis)

    if profile.include_servicing:
        add_servicing_section(doc, profile)

    add_product_section(doc, analysis)
    add_red_accounts_section(doc, analysis.red_accounts)
    add_headliners_section(doc, analysis.headliners)
    add_recommendations_section(doc, analysis.recommendations)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path
