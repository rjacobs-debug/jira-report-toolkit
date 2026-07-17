"""Analyze exported Jira issue CSV data."""

from __future__ import annotations

import csv
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


from jira_report.issue_assessment import assess_issue

TV_SUBCATS = [
    ("TV won't power on", r"\b(will not turn on|won.?t turn on|not turning on|will not power|won.?t power|no power)\b"),
    ("TV frozen / unresponsive", r"\b(tv frozen|frozen screen|tv not responding|stv not responding|unresponsive)\b"),
    ("TV down / offline", r"\b(tv down|stv down|tv offline|stv offline)\b"),
    ("No video signal", r"\b(no video|no signal|no picture|blank screen|black screen)\b"),
    ("No audio", r"\b(no audio|no sound|audio out)\b"),
    ("TV loading / boot issues", r"\b(tv loading|loading dots|tv boot|stv boot)\b"),
    ("Channel / guide issues", r"\b(tv channel|channel guide|no channels|guide not)\b"),
]

PS_SUBCATS = [
    ("Pillow speaker malfunction", r"\b(malfunction|not working|broken|damaged|replacement|missing)\b"),
    ("PS not controlling TV", r"\b(not controlling|not responding to pillow|pillow speaker not|ps not|buttons)\b"),
    ("PS power button", r"\b(power button)\b"),
]

RES_ACTIONS = [
    ("Patient-side / self-resolved", r"\b(patient|user able|working now|resolved itself|no action)\b"),
    ("Power cycle / reboot", r"\b(reboot|power cycle|cycled power|restart|powered off|unplug)\b"),
    ("Hardware replacement", r"\b(replace|replacement|swap|new unit|new tv|new pillow|shipped)\b"),
    ("Field service / on-site visit", r"\b(on.?site|dispatch|field|visit|technician)\b"),
    ("Remote config / software fix", r"\b(restart x|get started|orientation|config|remap|pair)\b"),
    ("Interface / backend restart", r"\b(interface|server|backend|rhapsody|queue)\b"),
    ("Escalated to Tier 2", r"\b(escalat|t2|tier 2)\b"),
]


@dataclass
class AnalysisResult:
    total_issues: int = 0
    date_range: tuple[str, str] = ("", "")
    status_counts: dict[str, int] = field(default_factory=dict)
    priority_counts: dict[str, int] = field(default_factory=dict)
    resolution_counts: dict[str, int] = field(default_factory=dict)
    yearly_volume: dict[str, int] = field(default_factory=dict)
    quarterly_volume: dict[str, int] = field(default_factory=dict)
    monthly_peak: list[tuple[str, int]] = field(default_factory=list)
    day_of_week: dict[str, int] = field(default_factory=dict)
    theme_counts: dict[str, int] = field(default_factory=dict)
    tv_subcats: dict[str, int] = field(default_factory=dict)
    ps_subcats: dict[str, int] = field(default_factory=dict)
    recurring_titles: list[tuple[str, int]] = field(default_factory=list)
    resolution_times: dict[str, float] = field(default_factory=dict)
    resolution_actions: dict[str, int] = field(default_factory=dict)
    label_counts: dict[str, int] = field(default_factory=dict)
    assignee_stats: list[tuple[str, int, float]] = field(default_factory=list)
    long_running: list[tuple[float, str, str]] = field(default_factory=list)
    non_standard_resolutions: list[tuple[str, str, str]] = field(default_factory=list)
    monitor_alerts: list[tuple[str, str]] = field(default_factory=list)
    hello_inbox: list[tuple[str, str]] = field(default_factory=list)
    instapower_count: int = 0
    t1_count: int = 0
    t2_count: int = 0
    tv_issue_count: int = 0
    ps_issue_count: int = 0


def parse_dt(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def load_issues(csv_path: Path) -> list[dict[str, str]]:
    csv.field_size_limit(sys.maxsize)
    with csv_path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def match_themes(text: str, patterns: list[tuple[str, str]]) -> list[str]:
    return [name for name, pat in patterns if re.search(pat, text, re.I)]


def analyze_issues(issues: list[dict[str, str]]) -> AnalysisResult:
    result = AnalysisResult(total_issues=len(issues))
    if not issues:
        return result

    created_dates: list[datetime] = []
    res_times: list[float] = []
    theme_counts: Counter[str] = Counter()
    tv_sub = Counter()
    ps_sub = Counter()
    summary_groups = Counter()
    action_counts = Counter()
    label_c = Counter()
    assignee_stats: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "hours": []})
    yearly = Counter()
    quarterly = Counter()
    monthly = Counter()
    dow = Counter()
    long_issues: list[tuple[float, dict[str, str]]] = []

    for issue in issues:
        assessment = assess_issue(issue)
        summary_text = issue.get("summary", "")
        full_text = f"{summary_text} {issue.get('description', '')} {issue.get('comments', '')}"

        theme_counts[assessment.theme] += 1

        if re.search(r"\b(tv|television|\bstv\b|entertainment|patient room tv|tv app)\b", full_text, re.I):
            result.tv_issue_count += 1
            subs = match_themes(full_text, TV_SUBCATS)
            if subs:
                for s in subs:
                    tv_sub[s] += 1
            else:
                tv_sub["Other TV issue"] += 1

        if re.search(r"pillow|call.?bell|callbell", full_text, re.I):
            result.ps_issue_count += 1
            subs = match_themes(full_text, PS_SUBCATS)
            if subs:
                for s in subs:
                    ps_sub[s] += 1
            else:
                ps_sub["General pillow speaker"] += 1

        norm = re.sub(r"\b\d+\b", "#", (issue.get("summary") or "").lower())
        norm = re.sub(r"\s+", " ", norm).strip()
        summary_groups[norm] += 1

        comments = issue.get("comments") or ""
        for name, pat in RES_ACTIONS:
            if re.search(pat, comments, re.I):
                action_counts[name] += 1

        for label in (issue.get("labels") or "").split(","):
            label = label.strip()
            if label:
                label_c[label] += 1

        assignee = (issue.get("assignee") or "Unassigned").strip()
        assignee_stats[assignee]["count"] += 1

        created = parse_dt(issue.get("created", ""))
        resolved = parse_dt(issue.get("resolved", ""))
        if created:
            created_dates.append(created)
            yearly[str(created.year)] += 1
            quarterly[f"{created.year}-Q{(created.month - 1) // 3 + 1}"] += 1
            monthly[created.strftime("%Y-%m")] += 1
            dow[created.strftime("%A")] += 1
        if created and resolved:
            hours = (resolved - created).total_seconds() / 3600
            res_times.append(hours)
            assignee_stats[assignee]["hours"].append(hours)
            if hours > 24:
                long_issues.append((hours, issue))

        if "InstaPower" in (issue.get("labels") or ""):
            result.instapower_count += 1
        if "MSOSupportT1" in (issue.get("labels") or ""):
            result.t1_count += 1
        if "MSOSupportT2" in (issue.get("labels") or ""):
            result.t2_count += 1
        if "monitoralert" in (issue.get("labels") or ""):
            result.monitor_alerts.append((issue.get("key", ""), issue.get("summary", "")))
        if re.search(r"hello inbox", issue.get("summary", ""), re.I):
            result.hello_inbox.append((issue.get("key", ""), issue.get("summary", "")))

        resolution = issue.get("resolution") or ""
        if resolution and resolution != "Done":
            result.non_standard_resolutions.append(
                (issue.get("key", ""), resolution, issue.get("summary", ""))
            )

    result.status_counts = dict(Counter(i.get("status") or "(empty)" for i in issues))
    result.priority_counts = dict(Counter(i.get("priority") or "(empty)" for i in issues))
    result.resolution_counts = dict(Counter(i.get("resolution") or "(empty)" for i in issues))
    result.theme_counts = dict(theme_counts.most_common())
    result.tv_subcats = dict(tv_sub.most_common())
    result.ps_subcats = dict(ps_sub.most_common())
    result.recurring_titles = summary_groups.most_common(15)
    result.resolution_actions = dict(action_counts.most_common())
    result.label_counts = dict(label_c.most_common(15))
    result.yearly_volume = dict(sorted(yearly.items()))
    result.quarterly_volume = dict(sorted(quarterly.items()))
    result.monthly_peak = monthly.most_common(5)
    result.day_of_week = {d: dow[d] for d in [
        "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"
    ]}

    if created_dates:
        result.date_range = (
            min(created_dates).strftime("%Y-%m-%d"),
            max(created_dates).strftime("%Y-%m-%d"),
        )

    if res_times:
        res_times.sort()
        result.resolution_times = {
            "median_hours": res_times[len(res_times) // 2],
            "mean_hours": sum(res_times) / len(res_times),
            "p90_hours": res_times[int(len(res_times) * 0.9)],
            "pct_over_24h": 100 * sum(1 for t in res_times if t > 24) / len(res_times),
            "pct_over_72h": 100 * sum(1 for t in res_times if t > 72) / len(res_times),
            "resolved_count": len(res_times),
        }

    stats = []
    for name, data in assignee_stats.items():
        med = sorted(data["hours"])[len(data["hours"]) // 2] if data["hours"] else 0.0
        stats.append((name, data["count"], med))
    result.assignee_stats = sorted(stats, key=lambda x: x[1], reverse=True)[:8]

    long_issues.sort(key=lambda x: x[0], reverse=True)
    result.long_running = [
        (hrs, issue.get("key", ""), issue.get("summary", "")) for hrs, issue in long_issues[:8]
    ]

    return result


def analyze_csv(csv_path: Path) -> AnalysisResult:
    return analyze_issues(load_issues(csv_path))
