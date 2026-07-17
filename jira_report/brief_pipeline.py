"""BiWeekly Support Brief pipeline."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from jira_report.brief_analyze import analyze_brief
from jira_report.brief_docx import build_brief_docx
from jira_report.brief_profile import BriefProfile
from jira_report.report_profile import REPORTS_DIR
from jira_report.generate_markdown import table
from jira_report.sources import load_all_sources


def generate_brief_markdown(profile: BriefProfile, analysis) -> str:
    lines = [
        f"# {profile.title}",
        "",
        f"**Period:** {profile.period_display()}",
        "",
        "## Executive Summary",
        "",
    ]
    for bullet in analysis.executive_summary:
        lines.append(f"- {bullet}")

    lines.extend(["", "## Product Performance", ""])
    rows = [["Metric", "Current", "Delta"]]
    for metric in analysis.product_metrics:
        rows.append([metric.label, str(metric.current), metric.delta or "—"])
    lines.append(table(rows))

    if analysis.red_accounts:
        lines.extend(["", "## Red Accounts", ""])
        for account in analysis.red_accounts:
            lines.extend([
                f"### {account.code} — VOL {account.volume} (Δ {account.delta or '—'})",
                "",
                account.narrative,
                "",
            ])

    if analysis.headliners:
        lines.extend(["", "## Headliners", ""])
        for headliner in analysis.headliners:
            lines.extend([
                f"### {headliner.title}",
                "",
                f"- Tickets: {', '.join(headliner.tickets)}",
                f"- Clients: {headliner.clients}",
                f"- Product: {headliner.product}",
                "",
                headliner.summary,
                "",
            ])

    if analysis.recommendations:
        lines.extend(["", "## Recommendations", ""])
        for index, rec in enumerate(analysis.recommendations, start=1):
            lines.append(f"{index}. **{rec.title}** — {rec.detail}")

    return "\n".join(lines) + "\n"


def run_brief_pipeline(
    profile: BriefProfile,
    output_dir: Path | None = None,
    *,
    skip_jira: bool = False,
) -> dict[str, Path]:
    out = output_dir or profile.output_dir()
    out.mkdir(parents=True, exist_ok=True)

    print(f"\n=== Building support brief: {profile.name} ===")
    print(f"Period: {profile.period_display()}")

    sources = load_all_sources(
        profile,
        out,
        report_profile_path=REPORTS_DIR / f"{profile.slug}.json",
        skip_jira=skip_jira,
    )
    if not sources:
        raise RuntimeError("No sources loaded. Check your brief profile.")

    analysis = analyze_brief(profile, sources)

    md_path = out / "support-brief.md"
    md_path.write_text(generate_brief_markdown(profile, analysis), encoding="utf-8")
    print(f"\n=== Publishing ===")
    print(f"  MD:   {md_path}")

    docx_path = out / "support-brief.docx"
    build_brief_docx(profile, analysis, docx_path)
    print(f"  DOCX: {docx_path}")

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "brief",
        "report_slug": profile.slug,
        "title": profile.title,
        "period": profile.period_display(),
        "source_count": len(sources),
        "metrics": [
            {"key": m.key, "label": m.label, "current": m.current, "delta": m.delta}
            for m in analysis.product_metrics
        ],
        "red_accounts": [
            {"code": ra.code, "volume": ra.volume, "delta": ra.delta}
            for ra in analysis.red_accounts
        ],
        "headliner_count": len(analysis.headliners),
        "recommendation_count": len(analysis.recommendations),
        "sources": [
            {
                "id": s.spec.id,
                "type": s.spec.type,
                "role": getattr(s.spec, "role", "general"),
                "title": s.spec.title,
                "records": s.record_count,
            }
            for s in sources
        ],
    }
    meta_path = out / "meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    return {"md": md_path, "docx": docx_path, "meta": meta_path}
