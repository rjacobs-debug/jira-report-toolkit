"""Analyze Jira data for BiWeekly Support Brief metrics."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from jira_report.analyze import AnalysisResult, analyze_issues
from jira_report.generate_markdown import fmt_hours
from jira_report.issue_assessment import summarize_normalized_themes
from jira_report.brief_profile import BriefProfile, HeadlinerSpec
from jira_report.sources import LoadedSource


PRIORITY_RANK = {
    "blocker": 0,
    "critical": 1,
    "highest": 1,
    "high": 2,
    "major": 2,
    "medium": 3,
    "minor": 4,
    "low": 5,
    "trivial": 6,
}


@dataclass
class MetricRow:
    key: str
    label: str
    current: int
    delta: str = ""
    source_title: str = ""


@dataclass
class RedAccountSummary:
    code: str
    label: str
    volume: int
    delta: str
    narrative: str
    top_themes: list[tuple[str, int]] = field(default_factory=list)
    open_count: int = 0


@dataclass
class Recommendation:
    title: str
    detail: str
    priority: str = "medium"


@dataclass
class BriefAnalysis:
    product_metrics: list[MetricRow] = field(default_factory=list)
    channel_snapshot: dict[str, int] = field(default_factory=dict)
    combined: AnalysisResult | None = None
    red_accounts: list[RedAccountSummary] = field(default_factory=list)
    headliners: list[HeadlinerSpec] = field(default_factory=list)
    recommendations: list[Recommendation] = field(default_factory=list)
    executive_summary: list[str] = field(default_factory=list)
    product_snapshot: str = ""


def format_delta(current: int, prior: int | float | None) -> str:
    if prior is None:
        return ""
    diff = current - int(prior)
    if diff == 0:
        return "0"
    sign = "+" if diff > 0 else ""
    return f"{sign}{diff}"


def priority_score(priority: str) -> int:
    return PRIORITY_RANK.get((priority or "").lower(), 99)


def summarize_themes(analysis: AnalysisResult, limit: int = 4) -> list[tuple[str, int]]:
    items = sorted(analysis.theme_counts.items(), key=lambda x: x[1], reverse=True)
    return items[:limit]


def build_red_account_narrative(
    analysis: AnalysisResult,
    *,
    account_label: str,
    issues: list[dict[str, str]],
) -> str:
    themes = summarize_themes(analysis)
    open_count = sum(
        1 for issue in issues
        if (issue.get("status") or "").lower() not in {"closed", "done", "resolved"}
    )
    resolved_count = analysis.resolution_times.get("resolved_count", 0)
    total = analysis.total_issues

    theme_text = ", ".join(f"{name.lower()} ({count})" for name, count in themes[:3])
    if not theme_text:
        theme_text = "general support requests"

    resolution_note = ""
    if analysis.long_running:
        resolution_note = (
            " A small number of escalated items remain under review."
            if open_count
            else " Most items were resolved through standard troubleshooting."
        )
    elif resolved_count and total:
        resolution_note = " Most items were resolved through standard troubleshooting."

    return (
        f"During this biweekly period, {account_label or 'this account'} reported "
        f"{total} support {'issue' if total == 1 else 'issues'}"
        f"{f' with {open_count} still open' if open_count else ''}. "
        f"Primary themes included {theme_text}.{resolution_note}"
    )


def infer_channel_counts(issues: list[dict[str, str]]) -> dict[str, int]:
    counts = Counter()
    for issue in issues:
        text = f"{issue.get('summary', '')} {issue.get('labels', '')}".lower()
        if re.search(r"hello inbox", text):
            counts["hello_inbox"] += 1
        if "monitoralert" in text or re.search(r"\bicinga\b", text):
            counts["icinga_alerts"] += 1
        if "MSOSupportT2" in (issue.get("labels") or ""):
            counts["t2_escalations"] += 1
        if re.search(r"\bphone\b|\bcall\b|\bcontact\b", text):
            counts["phone"] += 1
    return dict(counts)


def auto_headliner_from_issue(issue: dict[str, str]) -> HeadlinerSpec:
    summary = issue.get("summary", "")
    description = (issue.get("description") or "")[:1200]
    comments = (issue.get("comments") or "")[:800]
    body = f"{description}\n{comments}".strip()

    reported = summary
    driver = ""
    remediation = ""
    current_state = f"Status: {issue.get('status', 'Unknown')}"

    if body:
        sentences = re.split(r"(?<=[.!?])\s+", body.replace("\n", " "))
        sentences = [s.strip() for s in sentences if len(s.strip()) > 20]
        if len(sentences) > 1:
            driver = sentences[0][:280]
        if len(sentences) > 2:
            remediation = sentences[1][:280]
        if len(sentences) > 3:
            current_state = sentences[-1][:280]

    product = issue.get("components") or issue.get("project") or "Support"
    return HeadlinerSpec(
        tickets=[issue.get("key", "")],
        clients=issue.get("project", ""),
        product=product.split(",")[0] if product else "Support",
        title=summary[:120] or issue.get("key", "Incident"),
        summary=body[:900] or summary,
        reported_concern=reported[:280],
        confirmed_driver=driver[:280],
        remediation=remediation[:280],
        current_state=current_state[:280],
    )


def _format_counts(items: list[tuple[str, int]], limit: int = 5) -> str:
    return "; ".join(f"{name} ({count})" for name, count in items[:limit])


def generate_recommendations(
    profile: BriefProfile,
    combined: AnalysisResult,
    red_accounts: list[RedAccountSummary],
    product_metrics: list[MetricRow],
) -> list[Recommendation]:
    """Build leadership actions from measured ticket data only — no invented topics."""
    recs: list[Recommendation] = []
    if not combined or not combined.total_issues:
        return recs

    top_themes = summarize_themes(combined, 5)

    unresolved = next((m for m in product_metrics if m.key == "unresolved_issues"), None)
    if unresolved and unresolved.current > 0:
        recs.append(Recommendation(
            title=f"Open issue tickets: {unresolved.current}",
            detail=(
                f"{unresolved.current} unresolved issue tickets in this period"
                + (f" ({unresolved.delta} vs prior period)." if unresolved.delta else ".")
            ),
            priority="high" if unresolved.current >= 100 else "medium",
        ))

    pct_72 = combined.resolution_times.get("pct_over_72h", 0)
    resolved_n = combined.resolution_times.get("resolved_count", 0)
    if resolved_n and pct_72 > 0:
        over_72 = int(round(resolved_n * pct_72 / 100))
        median = combined.resolution_times.get("median_hours", 0)
        recs.append(Recommendation(
            title=f"Resolution time: median {fmt_hours(median)}",
            detail=(
                f"{resolved_n} resolved tickets; {pct_72:.0f}% ({over_72}) took longer than 72 hours."
            ),
            priority="high" if pct_72 >= 15 else "medium",
        ))

    for index, (theme, count) in enumerate(top_themes[:3]):
        detail = f"{theme} appeared in {count} tickets this period."
        recs.append(Recommendation(
            title=f"{theme}: {count} tickets",
            detail=detail,
            priority="high" if index == 0 else "medium",
        ))

    high_severity = next((m for m in product_metrics if m.key == "severity_1_2"), None)
    if high_severity and high_severity.current > 0:
        recs.append(Recommendation(
            title=f"Severity 1 & 2 tickets: {high_severity.current}",
            detail=(
                f"{high_severity.current} tickets at Severity Level 1 or 2"
                + (f" ({high_severity.delta} vs prior period)." if high_severity.delta else ".")
            ),
            priority="high" if high_severity.current >= 5 else "medium",
        ))

    t2_metric = next((m for m in product_metrics if m.key == "t2_escalations"), None)
    t2_count = t2_metric.current if t2_metric else combined.t2_count
    if t2_count > 0:
        recs.append(Recommendation(
            title=f"T2 escalations: {t2_count}",
            detail=(
                f"{t2_count} tickets with T2 escalation labels or routing"
                + (
                    f" ({t2_metric.delta} vs prior period)."
                    if t2_metric and t2_metric.delta
                    else "."
                )
            ),
            priority="medium",
        ))

    for account in red_accounts:
        if account.volume < 8:
            continue
        theme_text = _format_counts(account.top_themes, 3) or "no theme classification"
        delta = f" ({account.delta} vs prior period)" if account.delta else ""
        recs.append(Recommendation(
            title=f"{account.code}: {account.volume} tickets",
            detail=f"{account.label}: {account.volume} tickets{delta}. Themes: {theme_text}.",
            priority="high",
        ))

    if combined.long_running:
        examples = "; ".join(
            f"{key} — {summary[:80]}{'…' if len(summary) > 80 else ''} ({fmt_hours(hrs)})"
            for hrs, key, summary in combined.long_running[:5]
        )
        recs.append(Recommendation(
            title=f"Longest resolutions: {len(combined.long_running)} tickets over 24 hours",
            detail=f"Examples from ticket data: {examples}.",
            priority="medium",
        ))

    top_actions = sorted(
        combined.resolution_actions.items(),
        key=lambda x: x[1],
        reverse=True,
    )
    if top_actions:
        recs.append(Recommendation(
            title="Actions recorded in ticket comments",
            detail=f"Top resolution actions: {_format_counts(top_actions)}.",
            priority="low",
        ))

    recurring = combined.recurring_titles[:5]
    if recurring:
        recs.append(Recommendation(
            title="Most repeated issue summaries",
            detail=f"Recurring ticket text: {_format_counts(recurring)}.",
            priority="low",
        ))

    return recs[:8]


def _metric_by_keys(product_metrics: list[MetricRow], *keys: str) -> MetricRow | None:
    for key in keys:
        match = next((m for m in product_metrics if m.key == key), None)
        if match:
            return match
    return None


def build_executive_summary(
    profile: BriefProfile,
    product_metrics: list[MetricRow],
    combined: AnalysisResult,
    red_accounts: list[RedAccountSummary],
    issues: list[dict[str, str]] | None = None,
) -> list[str]:
    bullets: list[str] = []
    created = _metric_by_keys(product_metrics, "created_issues", "issue_tickets")
    resolved = _metric_by_keys(product_metrics, "resolved_issues")
    unresolved = _metric_by_keys(product_metrics, "unresolved_issues")

    if created:
        delta = f" ({created.delta} vs prior period)" if created.delta else ""
        bullets.append(f"{created.current:,} issue tickets created{delta}.")
    if resolved:
        delta = f" ({resolved.delta} vs prior period)" if resolved.delta else ""
        bullets.append(f"{resolved.current:,} issue tickets resolved{delta}.")
    if unresolved:
        delta = f" ({unresolved.delta} vs prior period)" if unresolved.delta else ""
        bullets.append(f"{unresolved.current:,} unresolved issue tickets remain{delta}.")

    if issues:
        top = summarize_normalized_themes(issues, limit=4)
    elif combined.theme_counts:
        top = summarize_themes(combined, 4)
    else:
        top = []

    if top:
        theme_line = ", ".join(f"{name} ({count})" for name, count in top)
        bullets.append(f"Top recurring issue types: {theme_line}.")

    active_red = [ra for ra in red_accounts if ra.volume > 0]
    if active_red:
        codes = ", ".join(ra.code for ra in active_red[:4])
        bullets.append(f"Elevated activity observed at: {codes}.")

    if combined.resolution_times:
        median = combined.resolution_times.get("median_hours", 0)
        bullets.append(f"Median time to resolution: {fmt_hours(median)}.")

    return bullets[:6]


def analyze_brief(
    profile: BriefProfile,
    sources: list[LoadedSource],
) -> BriefAnalysis:
    result = BriefAnalysis()
    all_issues: list[dict[str, str]] = []
    metric_rows: list[MetricRow] = []

    for loaded in sources:
        spec = loaded.spec
        role = getattr(spec, "role", "general")
        issues = loaded.issues
        all_issues.extend(issues)

        if role == "metric":
            key = getattr(spec, "metric_key", "") or spec.id
            label = getattr(spec, "metric_label", "") or spec.title
            prior = profile.prior_period.get(key)
            metric_rows.append(MetricRow(
                key=key,
                label=label,
                current=len(issues),
                delta=format_delta(len(issues), prior),
                source_title=spec.title,
            ))
        elif role == "red_account":
            analysis = analyze_issues(issues)
            code = getattr(spec, "account_code", "") or spec.id.upper()
            label = getattr(spec, "account_label", "") or spec.title
            prior_vol = getattr(spec, "prior_volume", None)
            if prior_vol is None:
                prior_vol = profile.prior_period.get(f"red_{code.lower()}")
            result.red_accounts.append(RedAccountSummary(
                code=code,
                label=label,
                volume=len(issues),
                delta=format_delta(len(issues), prior_vol),
                narrative=build_red_account_narrative(
                    analysis,
                    account_label=label,
                    issues=issues,
                ),
                top_themes=summarize_themes(analysis),
                open_count=sum(
                    1 for i in issues
                    if (i.get("status") or "").lower() not in {"closed", "done", "resolved"}
                ),
            ))
        elif role == "headliner" and not profile.headliners_manual:
            ranked = sorted(issues, key=lambda i: priority_score(i.get("priority", "")))
            for issue in ranked[: profile.max_auto_headliners]:
                result.headliners.append(auto_headliner_from_issue(issue))

    if profile.headliners_manual:
        result.headliners = list(profile.headliners_manual)

    unique_issue_list: list[dict[str, str]] = []
    if all_issues:
        unique_issues: dict[str, dict[str, str]] = {}
        for issue in all_issues:
            key = issue.get("key", "")
            if key and key not in unique_issues:
                unique_issues[key] = issue
            elif not key:
                unique_issues[f"__anon_{len(unique_issues)}"] = issue
        unique_issue_list = list(unique_issues.values())
        result.combined = analyze_issues(unique_issue_list)
        result.channel_snapshot = infer_channel_counts(unique_issue_list)

    result.red_accounts.sort(key=lambda ra: ra.volume, reverse=True)
    result.red_accounts = result.red_accounts[: profile.max_red_accounts]

    default_metric_keys = {
        "created_issues": "Total Created Issue Tickets",
        "resolved_issues": "Resolved Issue Tickets",
        "unresolved_issues": "Unresolved Issue Tickets",
        "severity_1_2": "Tickets at Severity Level 1 & 2",
        "t2_escalations": "T2 Escalations",
        "change_requests": "Total Created Change Request Tickets",
    }
    existing_keys = {row.key for row in metric_rows}
    if result.combined and not metric_rows:
        metric_rows = [
            MetricRow(
                key="total_issues",
                label="Total Issues Analyzed",
                current=result.combined.total_issues,
                delta=format_delta(
                    result.combined.total_issues,
                    profile.prior_period.get("total_issues"),
                ),
            )
        ]

    for key, label in default_metric_keys.items():
        if key in existing_keys:
            continue
        if key == "t2_escalations" and result.combined:
            count = result.combined.t2_count
        elif key == "severity_1_2" and result.combined:
            count = sum(
                result.combined.priority_counts.get(name, 0)
                for name in ("Blocker", "Critical", "Highest", "High", "Major", "1", "2")
            )
        else:
            continue
        metric_rows.append(MetricRow(
            key=key,
            label=label,
            current=count,
            delta=format_delta(count, profile.prior_period.get(key)),
        ))

    result.product_metrics = metric_rows
    result.recommendations = generate_recommendations(
        profile,
        result.combined or AnalysisResult(),
        result.red_accounts,
        metric_rows,
    )

    result.executive_summary = build_executive_summary(
        profile,
        metric_rows,
        result.combined or AnalysisResult(),
        result.red_accounts,
        issues=unique_issue_list,
    )

    snapshots: list[str] = []
    channels = result.channel_snapshot
    if channels.get("phone"):
        snapshots.append(f"{channels['phone']} requests/issues tracked via phone-related tickets")
    if channels.get("hello_inbox"):
        snapshots.append(f"{channels['hello_inbox']} requests/issues via Hello Inbox")
    if channels.get("icinga_alerts"):
        snapshots.append(f"{channels['icinga_alerts']} Icinga/monitor alerts")
    if result.combined:
        sev = sum(
            result.combined.priority_counts.get(name, 0)
            for name in ("Blocker", "Critical", "Highest", "High", "Major")
        )
        if sev:
            snapshots.append(f"{sev} high-severity tickets")
    result.product_snapshot = (
        "Channel snapshot: " + "; ".join(snapshots) + "."
        if snapshots
        else "Review product metrics below for period activity and movement versus prior period."
    )

    return result
