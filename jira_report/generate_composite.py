"""Generate a combined markdown report from multiple sources."""

from __future__ import annotations

from datetime import date

from jira_report.analyze import AnalysisResult, analyze_issues
from jira_report.generate_markdown import (
    fmt_hours,
    generate_issue_appendix,
    generate_issue_index,
    pct,
    table,
    truncate_text,
)
from jira_report.report_profile import ReportProfile
from jira_report.sources import LoadedSource


def generate_jira_section(source: LoadedSource) -> list[str]:
    spec = source.spec
    analysis = analyze_issues(source.issues)
    total = analysis.total_issues
    start, end = analysis.date_range
    rt = analysis.resolution_times

    lines = [
        f"## {spec.title}",
        "",
    ]
    if spec.description:
        lines.extend([spec.description, ""])
    if spec.jql:
        lines.extend([f"**JQL:** `{spec.jql}`", ""])
    lines.extend([
        f"**Tickets exported:** {total}"
        + (f" · **Date range:** {start} to {end}" if start else ""),
        "",
    ])

    if total == 0:
        lines.extend(["_(No tickets matched this query.)_", ""])
        return lines

    lines.extend(["### Summary", ""])
    if rt:
        lines.append(
            f"- Median resolution: **{fmt_hours(rt['median_hours'])}** · "
            f"Within 24h: **{100 - rt['pct_over_24h']:.1f}%**"
        )
    if analysis.tv_issue_count:
        lines.append(
            f"- TV / entertainment: **{analysis.tv_issue_count}** ({pct(analysis.tv_issue_count, total)})"
        )
    if analysis.ps_issue_count:
        lines.append(
            f"- Pillow speaker: **{analysis.ps_issue_count}** ({pct(analysis.ps_issue_count, total)})"
        )
    if analysis.theme_counts:
        top_themes = sorted(analysis.theme_counts.items(), key=lambda x: -x[1])[:5]
        theme_text = ", ".join(f"{name} ({count})" for name, count in top_themes)
        lines.append(f"- Top themes: {theme_text}")
    lines.append("")

    if analysis.yearly_volume:
        lines.extend(["### Volume by Year", ""])
        yr_rows = [["Year", "Issues"]]
        for year, count in analysis.yearly_volume.items():
            yr_rows.append([year, str(count)])
        lines.append(table(yr_rows))
        lines.append("")

    if analysis.resolution_actions:
        lines.extend(["### Common Fixes (from comments)", ""])
        action_rows = [["Action", "Count", "%"]]
        for name, count in list(analysis.resolution_actions.items())[:6]:
            action_rows.append([name, str(count), pct(count, total)])
        lines.append(table(action_rows))
        lines.append("")

    if spec.include_index:
        lines.extend(["### Issue Index", ""])
        lines.append(generate_issue_index(source.issues))
        lines.append("")

    if spec.include_appendix:
        lines.extend([generate_issue_appendix(source.issues), ""])

    return lines


def generate_csv_section(source: LoadedSource) -> list[str]:
    spec = source.spec
    lines = [
        f"## {spec.title}",
        "",
    ]
    if spec.description:
        lines.extend([spec.description, ""])
    lines.extend([
        f"**Rows:** {source.record_count}",
        f"**Source file:** `{source.data_path.name if source.data_path else ''}`",
        "",
    ])

    if not source.csv_rows:
        lines.extend(["_(Empty dataset.)_", ""])
        return lines

    max_rows = spec.max_table_rows
    preview = source.csv_rows[:max_rows]
    columns = source.csv_columns[:8]

    rows = [columns]
    for row in preview:
        rows.append([truncate_text(str(row.get(col, "")), 80) for col in columns])

    lines.extend(["### Data Preview", ""])
    lines.append(table(rows))
    lines.append("")
    if source.record_count > max_rows:
        lines.append(
            f"_Showing first {max_rows} of {source.record_count} rows. "
            f"See `{source.data_path}` for the full dataset._"
        )
        lines.append("")
    return lines


def generate_markdown_section(source: LoadedSource) -> list[str]:
    spec = source.spec
    lines = [
        f"## {spec.title}",
        "",
    ]
    if spec.description:
        lines.extend([spec.description, ""])
    if source.data_path:
        lines.extend([f"**Source file:** `{source.data_path.name}`", ""])
    content = source.markdown.strip()
    if content.startswith("# "):
        content = content.split("\n", 1)[1].strip()
    lines.extend([content, ""])
    return lines


def generate_combined_overview(profile: ReportProfile, sources: list[LoadedSource]) -> list[str]:
    jira_sources = [s for s in sources if s.issues]
    all_issues = [issue for source in jira_sources for issue in source.issues]
    total_jira = len(all_issues)

    lines = [
        "## Combined Overview",
        "",
    ]
    if profile.description:
        lines.extend([profile.description, ""])

    overview_rows = [["Source", "Type", "Records"]]
    for source in sources:
        overview_rows.append([source.spec.title, source.spec.type, str(source.record_count)])
    lines.extend(["### Sources in This Report", "", table(overview_rows), ""])

    if total_jira and profile.include_combined_analysis:
        analysis = analyze_issues(all_issues)
        lines.extend([
            f"### All Jira Tickets Combined ({total_jira} total)",
            "",
        ])
        if analysis.date_range[0]:
            lines.append(f"**Combined date range:** {analysis.date_range[0]} to {analysis.date_range[1]}")
            lines.append("")
        if analysis.resolution_times:
            rt = analysis.resolution_times
            lines.append(
                f"- Median resolution across all Jira sources: **{fmt_hours(rt['median_hours'])}**"
            )
        if analysis.tv_issue_count:
            lines.append(
                f"- TV / entertainment (combined): **{analysis.tv_issue_count}** "
                f"({pct(analysis.tv_issue_count, total_jira)})"
            )
        if analysis.recurring_titles:
            lines.extend(["", "**Most repeated summaries (all Jira sources):**", ""])
            recur_rows = [["Count", "Summary"]]
            for title, count in analysis.recurring_titles[:8]:
                recur_rows.append([str(count), title[:90]])
            lines.append(table(recur_rows))
        lines.append("")

    if total_jira and profile.include_combined_index:
        lines.extend(["### Combined Jira Issue Index", ""])
        lines.append(generate_issue_index(all_issues))
        lines.append("")

    return lines


def generate_composite_report(profile: ReportProfile, sources: list[LoadedSource]) -> str:
    today = date.today()
    report_date = f"{today.strftime('%B')} {today.day}, {today.year}"

    lines = [
        f"# {profile.title}",
        "",
        f"**Report date:** {report_date}",
    ]
    if profile.account_label:
        lines.append(f"**Account / scope:** {profile.account_label}")
    lines.extend([
        f"**Sources:** {len(sources)} datasets",
        "",
        "---",
        "",
        "## Table of Contents",
        "",
    ])

    toc = ["1. Combined Overview"]
    for index, source in enumerate(sources, start=2):
        toc.append(f"{index}. {source.spec.title} ({source.spec.type})")
    lines.extend([f"- {item}" for item in toc])
    lines.extend(["", "---", ""])

    lines.extend(generate_combined_overview(profile, sources))
    lines.extend(["---", ""])

    for source in sources:
        if source.spec.type == "jira" or source.issues:
            lines.extend(generate_jira_section(source))
        elif source.spec.type == "csv":
            lines.extend(generate_csv_section(source))
        elif source.spec.type == "markdown":
            lines.extend(generate_markdown_section(source))
        lines.extend(["---", ""])

    lines.append(
        f"*Combined report generated from profile `{profile.slug}` "
        f"with {len(sources)} source(s).*"
    )
    return "\n".join(lines) + "\n"
