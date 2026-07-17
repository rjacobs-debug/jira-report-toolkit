"""Generate leadership summary markdown from analysis results."""

from __future__ import annotations

from datetime import date
from typing import Any

from jira_report.analyze import AnalysisResult

DETAIL_TEXT_LIMIT = 8000


def pct(part: int, whole: int) -> str:
    if whole == 0:
        return "0%"
    return f"{100 * part / whole:.1f}%"


def fmt_hours(hours: float) -> str:
    if hours < 1:
        return f"~{int(hours * 60)} min"
    if hours < 24:
        return f"{hours:.1f}h"
    return f"{hours / 24:.0f} days"


def table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    header = rows[0]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "|".join(["---"] * len(header)) + "|",
    ]
    for row in rows[1:]:
        padded = row + [""] * (len(header) - len(row))
        lines.append("| " + " | ".join(padded[: len(header)]) + " |")
    return "\n".join(lines)


def truncate_text(text: str, limit: int = DETAIL_TEXT_LIMIT) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n\n...[truncated; see issues.csv for full text]"


def generate_issue_index(issues: list[dict[str, str]]) -> str:
    rows = [["Ticket", "Summary", "Status", "Priority", "Assignee", "Created", "Resolved"]]
    for issue in issues:
        rows.append([
            issue.get("key", ""),
            truncate_text(issue.get("summary", ""), 120),
            issue.get("status", ""),
            issue.get("priority", ""),
            issue.get("assignee", ""),
            (issue.get("created") or "")[:10],
            (issue.get("resolved") or "")[:10],
        ])
    return table(rows)


def generate_issue_appendix(issues: list[dict[str, str]]) -> str:
    blocks: list[str] = [
        "---",
        "",
        "## Appendix: Full Issue Details",
        "",
        f"This section includes all **{len(issues)}** exported tickets with descriptions and comments.",
        "",
    ]

    for index, issue in enumerate(issues, start=1):
        key = issue.get("key", "")
        summary = issue.get("summary", "")
        blocks.extend([
            f"### {index}. {key} — {summary}",
            "",
            table([
                ["Field", "Value"],
                ["Status", issue.get("status", "")],
                ["Type", issue.get("issue_type", "")],
                ["Priority", issue.get("priority", "")],
                ["Resolution", issue.get("resolution", "")],
                ["Assignee", issue.get("assignee", "")],
                ["Reporter", issue.get("reporter", "")],
                ["Created", issue.get("created", "")],
                ["Updated", issue.get("updated", "")],
                ["Resolved", issue.get("resolved", "")],
                ["Labels", issue.get("labels", "")],
                ["Components", issue.get("components", "")],
                ["Fix versions", issue.get("fix_versions", "")],
                ["Comment count", issue.get("comment_count", "0")],
            ]),
            "",
            "**Description**",
            "",
            truncate_text(issue.get("description", "")) or "_(empty)_",
            "",
        ])

        comments = (issue.get("comments") or "").strip()
        if comments:
            blocks.extend([
                "**Comments**",
                "",
                truncate_text(comments),
                "",
            ])
        else:
            blocks.extend(["**Comments**", "", "_(none)_", ""])

    return "\n".join(blocks)


def generate_report(
    analysis: AnalysisResult,
    *,
    title: str,
    account_label: str = "",
    jql: str = "",
    source_file: str = "issues.csv",
    issues: list[dict[str, str]] | None = None,
) -> str:
    total = analysis.total_issues
    start, end = analysis.date_range
    today = date.today()
    report_date = f"{today.strftime('%B')} {today.day}, {today.year}"

    tv_count = analysis.tv_issue_count
    ps_count = analysis.ps_issue_count
    tv_pct = pct(tv_count, total)
    ps_pct = pct(ps_count, total)

    rt = analysis.resolution_times
    median_h = rt.get("median_hours", 0)
    pct_24h = 100 - rt.get("pct_over_24h", 0) if rt else 0

    top_recurring = analysis.recurring_titles[:8]
    tv_down = next((c for t, c in analysis.recurring_titles if "tv down" in t), 0)
    tv_power = sum(c for t, c in analysis.recurring_titles if "power on" in t or "turn on" in t)

    lines: list[str] = [
        f"# {title}",
        "",
        f"**Source:** `{source_file}`",
    ]
    if account_label:
        lines.append(f" · **Account:** {account_label}")
    lines.extend([
        f"**Report date:** {report_date}",
        "",
        "---",
        "",
        "## Executive Summary",
        "",
        f"This export contains **{total} support issues**"
        + (f" spanning **{start} through {end}**" if start else "")
        + ". "
        + (
            "The support profile is dominated by **in-room patient entertainment hardware** — "
            "TVs and pillow speakers — rather than software or integration work."
            if tv_pct.startswith(("7", "8", "9"))
            else "Issue themes vary across the dataset; see categories below."
        ),
        "",
        "**Key takeaways for leadership:**",
        "",
    ])

    if tv_count:
        lines.append(
            f"1. **{tv_pct} of issues are TV/entertainment related.** "
            f"Top recurring patterns include TV Down ({tv_down}×) and power-on failures ({tv_power}× combined variants)."
        )
    if ps_count:
        lines.append(
            f"2. **{ps_pct} involve pillow speakers** — malfunctions, missing units, or failure to control the TV."
        )
    if rt:
        lines.append(
            f"3. **Median resolution is {fmt_hours(median_h)}.** "
            f"{pct_24h:.0f}% resolve within 24 hours."
        )

    yearly = analysis.yearly_volume
    if len(yearly) >= 2:
        years = sorted(yearly.keys())
        lines.append(
            f"4. **Volume trend:** {yearly.get(years[0], 0)} issues in {years[0]} → "
            f"{yearly.get(years[-1], 0)} in {years[-1]}."
        )

    hw_replace = analysis.resolution_actions.get("Hardware replacement", 0)
    if hw_replace:
        lines.append(
            f"5. **Hardware replacement** appears in ~{pct(hw_replace, total)} of tickets — "
            "a significant recurring cost driver."
        )

    lines.extend(["", "---", "", "## Volume & Trends", ""])

    if analysis.yearly_volume:
        yr_rows = [["Year", "Issues"]]
        for year, count in analysis.yearly_volume.items():
            yr_rows.append([year, str(count)])
        lines.append(table(yr_rows))
        lines.append("")

    if analysis.monthly_peak:
        peaks = ", ".join(f"{m} ({c})" for m, c in analysis.monthly_peak[:3])
        lines.append(f"**Peak months:** {peaks}")
        lines.append("")

    if analysis.quarterly_volume:
        lines.extend(["**Quarterly trend (recent):**", ""])
        q_rows = [["Quarter", "Issues"]]
        for q, count in list(analysis.quarterly_volume.items())[-6:]:
            q_rows.append([q, str(count)])
        lines.append(table(q_rows))
        lines.append("")

    lines.extend(["---", "", "## Issue Categories & Common Themes", ""])

    if tv_count:
        lines.extend([
            f"### TV / Patient Entertainment ({tv_count} issues — {tv_pct})",
            "",
            table(
                [["Sub-category", "Count"]]
                + [[k, str(v)] for k, v in analysis.tv_subcats.items()]
            ),
            "",
            "**Most repeated ticket titles:**",
            "",
            table(
                [["Occurrences", "Issue"]]
                + [[str(c), t[:80]] for t, c in top_recurring if "tv" in t or "stv" in t or "audio" in t or "signal" in t][:8]
                or [["—", "—"]]
            ),
            "",
        ])

    if ps_count:
        lines.extend([
            f"### Pillow Speaker / Call Bell ({ps_count} issues — {ps_pct})",
            "",
            table(
                [["Sub-category", "Count"]]
                + [[k, str(v)] for k, v in analysis.ps_subcats.items()]
            ),
            "",
        ])

    other_themes = [
        (name, count)
        for name, count in analysis.theme_counts.items()
        if name not in ("TV / Entertainment", "Pillow Speaker / Call Bell", "Other / Uncategorized")
        and count >= max(3, total * 0.01)
    ]
    if other_themes:
        lines.extend(["### Other Notable Themes", ""])
        for name, count in sorted(other_themes, key=lambda x: -x[1])[:6]:
            lines.append(f"- **{name}:** {count} issues ({pct(count, total)})")
        lines.append("")

    lines.extend(["---", "", "## Resolution Performance", ""])

    if rt:
        lines.append(
            table([
                ["Metric", "Value"],
                ["Median resolution time", f"**{fmt_hours(rt['median_hours'])}**"],
                ["Mean resolution time", f"{rt['mean_hours']:.1f} hours"],
                ["90th percentile", fmt_hours(rt["p90_hours"])],
                ["Resolved within 24 hours", f"{100 - rt['pct_over_24h']:.1f}%"],
                ["Issues exceeding 72 hours", f"{rt['pct_over_72h']:.1f}%"],
            ])
        )
        lines.append("")

    if analysis.resolution_counts:
        res_summary = " · ".join(
            f"{pct(c, total)} {k}" for k, c in sorted(
                analysis.resolution_counts.items(), key=lambda x: -x[1]
            )[:4]
        )
        lines.extend([f"**Resolution status:** {res_summary}", ""])

    if analysis.resolution_actions:
        lines.extend([
            "### How Issues Are Fixed (from ticket comments)",
            "",
            table(
                [["Resolution action", "Issues", "%"]]
                + [
                    [name, str(count), pct(count, total)]
                    for name, count in analysis.resolution_actions.items()
                ]
            ),
            "",
        ])

    lines.extend(["---", "", "## Support Operations", ""])

    if analysis.t1_count or analysis.t2_count:
        lines.extend([
            "### Tier Distribution",
            "",
            table([
                ["Label", "Issues", "%"],
                ["MSOSupportT1", str(analysis.t1_count), pct(analysis.t1_count, total)],
                ["MSOSupportT2", str(analysis.t2_count), pct(analysis.t2_count, total)],
            ]),
            "",
        ])

    if analysis.assignee_stats:
        lines.extend([
            "### Top Assignees",
            "",
            table(
                [["Assignee", "Issues", "Median Resolution"]]
                + [
                    [name, str(count), fmt_hours(med) if med else "—"]
                    for name, count, med in analysis.assignee_stats
                ]
            ),
            "",
        ])

    if analysis.priority_counts:
        lines.extend([
            "### Priority",
            "",
        ])
        for priority, count in sorted(analysis.priority_counts.items(), key=lambda x: -x[1]):
            lines.append(f"- **{priority}:** {count} ({pct(count, total)})")
        lines.append("")

    if analysis.long_running:
        lines.extend([
            "---",
            "",
            "## Outliers & Items Requiring Attention",
            "",
            "### Long-Running Issues (>24 hours)",
            "",
            table(
                [["Duration", "Ticket", "Summary"]]
                + [[fmt_hours(hrs), key, summary[:70]] for hrs, key, summary in analysis.long_running]
            ),
            "",
        ])

    if analysis.non_standard_resolutions:
        lines.extend([
            "### Non-Standard Closures",
            "",
            table(
                [["Ticket", "Resolution", "Summary"]]
                + [[k, r, s[:60]] for k, r, s in analysis.non_standard_resolutions]
            ),
            "",
        ])

    lines.extend([
        "---",
        "",
        "## Recommended Actions",
        "",
        "1. **Hardware lifecycle review** — Analyze device age and failure rates by unit/floor.",
        "2. **Proactive replacement** — Target recurring power-on and pillow speaker failures.",
        "3. **Self-service playbooks** — Many issues resolve with reboot alone; in-room guides may reduce volume.",
        "4. **Monitor infrastructure alerts** — Review recurring disk/interface alerts before they become outages.",
        "5. **Track volume trends** — Compare quarterly issue counts to detect improvement or regression.",
        "",
        "---",
        "",
        "## Issue Index",
        "",
    ])

    if issues:
        lines.append(generate_issue_index(issues))
        lines.append("")
        lines.extend(generate_issue_appendix(issues).splitlines())
    else:
        lines.append("_Issue details unavailable — re-run export to include appendix._")
        lines.append("")

    lines.extend([
        "---",
        "",
    ])

    if jql:
        lines.append(f"*Generated from Jira JQL: `{jql}`*")
    else:
        lines.append(f"*Generated from {source_file}*")

    return "\n".join(lines) + "\n"
