"""Leadership KPI calculations for the interactive dashboard."""

from __future__ import annotations

import csv
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jira_report.analyze import AnalysisResult, parse_dt
from jira_report.brief_analyze import BriefAnalysis

HIGH_PRIORITY = {"blocker", "critical", "highest", "high", "major", "1", "2"}
CLOSED_STATUSES = {"closed", "done", "resolved"}


def is_high_priority(priority: str) -> bool:
    return (priority or "").lower() in HIGH_PRIORITY or any(
        p in (priority or "").lower() for p in ("critical", "highest", "blocker")
    )


def is_open(status: str) -> bool:
    return (status or "").lower() not in CLOSED_STATUSES


def resolution_hours(issue: dict[str, str]) -> float | None:
    created = parse_dt(issue.get("created", ""))
    resolved = parse_dt(issue.get("resolved", ""))
    if created and resolved:
        return (resolved - created).total_seconds() / 3600
    return None


def age_days(issue: dict[str, str], *, now: datetime | None = None) -> float | None:
    created = parse_dt(issue.get("created", ""))
    if not created or not is_open(issue.get("status", "")):
        return None
    now = now or datetime.now(timezone.utc)
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return (now - created).total_seconds() / 86400


def fmt_hours(hours: float) -> str:
    if hours < 1:
        return f"{int(hours * 60)} min"
    if hours < 24:
        return f"{hours:.1f} hrs"
    return f"{hours / 24:.1f} days"


def extract_jql_date_range(jql: str) -> tuple[str | None, str | None]:
    """Parse created >= / <= bounds from JQL for dashboard date pickers."""
    gte = re.search(r'created\s*>=\s*["\']?(\d{4}-\d{2}-\d{2})', jql or "", re.I)
    lte = re.search(r'created\s*<=\s*["\']?(\d{4}-\d{2}-\d{2})', jql or "", re.I)
    return (
        gte.group(1) if gte else None,
        lte.group(1) if lte else None,
    )


def is_client_account_query(name: str, jql: str) -> bool:
    """True for per-account JQL queries (Account filter), not channel/portfolio slices."""
    text = jql or ""
    return bool(
        re.search(r"\bAccount\s*=", text, re.I)
        or re.search(r"\bAccount\s+in\s*\(", text, re.I)
    )


_CLIENT_NAME_RE = re.compile(r"^(.+?)\s*\(([A-Z0-9-]+)\)\s*$")
_JQL_ACCOUNT_BRACKET_RE = re.compile(r'"([A-Z0-9-]+)\s*\[([A-Z0-9/-]+)\]:\s*([^"]*)"')
_TITLE_PARENS_RE = re.compile(r"\(([^)]+)\)\s*$")
_TITLE_TRAIL_CODE_RE = re.compile(r"[-–]\s*([A-Z0-9-]+)\s*$")


def parse_client_name(name: str) -> tuple[str, str]:
    """Split 'Account Name (CODE)' into account name and client code."""
    text = (name or "").strip()
    match = _CLIENT_NAME_RE.match(text)
    if match:
        return match.group(1).strip(), match.group(2)
    return text, ""


def extract_account_code_from_jql(jql: str, title: str = "") -> str:
    """Extract parent account code from JQL Account filter values."""
    entries: list[tuple[str, str]] = []
    for match in _JQL_ACCOUNT_BRACKET_RE.finditer(jql or ""):
        prefix_code = match.group(1).strip()
        bracket_code = match.group(2).strip()
        description = match.group(3).strip()
        if bracket_code.upper() != "N/A":
            entries.append((bracket_code, description))
        elif prefix_code.upper() != "N/A":
            entries.append((prefix_code, description))
    if not entries:
        return ""
    codes: Counter[str] = Counter(code for code, _ in entries)
    if len(codes) == 1:
        return next(iter(codes))
    if title:
        title_words = [
            w for w in re.sub(r"[^\w\s]", " ", title.lower()).split()
            if len(w) > 2
        ]
        best_code, best_score = "", 0
        for bracket_code, description in entries:
            desc_l = description.lower()
            score = sum(1 for w in title_words if w in desc_l)
            if score > best_score:
                best_code, best_score = bracket_code, score
        if best_code:
            return best_code
    return codes.most_common(1)[0][0]


def _jql_servedby_codes(jql: str) -> Counter[str]:
    """Count servedby/parent codes from JQL Account values."""
    codes: Counter[str] = Counter()
    for match in _JQL_ACCOUNT_BRACKET_RE.finditer(jql or ""):
        prefix_code = match.group(1).strip()
        bracket_code = match.group(2).strip()
        if bracket_code.upper() != "N/A":
            codes[bracket_code.upper()] += 1
        elif prefix_code.upper() != "N/A":
            codes[prefix_code.upper()] += 1
    return codes


def extract_account_code_from_title(name: str) -> str:
    """Extract account code from title parens, comma lists, or trailing suffix."""
    text = (name or "").strip()
    match = _TITLE_PARENS_RE.search(text)
    if match:
        inner = match.group(1).strip()
        if re.fullmatch(r"[A-Z0-9-]+", inner):
            return inner
        parts = [p.strip() for p in re.split(r",\s*", inner) if p.strip()]
        for part in parts:
            if re.fullmatch(r"[A-Z0-9-]+", part):
                return part
    trail = _TITLE_TRAIL_CODE_RE.search(text)
    if trail:
        return trail.group(1)
    return ""


def resolve_client_account_code(name: str, jql: str = "") -> tuple[str, str]:
    """Resolve display account name and account code from query title and JQL."""
    text = (name or "").strip()
    account_name = _TITLE_PARENS_RE.sub("", text).strip()
    account_name = _TITLE_TRAIL_CODE_RE.sub("", account_name).strip() or text

    jql_codes = _jql_servedby_codes(jql)
    if len(jql_codes) == 1:
        return account_name, next(iter(jql_codes))
    if jql_codes:
        top_count = jql_codes.most_common(1)[0][1]
        leaders = [code for code, count in jql_codes.items() if count == top_count]
        if len(leaders) == 1:
            return account_name, leaders[0]
        jql_code = extract_account_code_from_jql(jql, text)
        if jql_code:
            return account_name, jql_code
        return account_name, jql_codes.most_common(1)[0][0]

    single = _CLIENT_NAME_RE.match(text)
    if single:
        return single.group(1).strip(), single.group(2)

    multi = _TITLE_PARENS_RE.search(text)
    if multi:
        inner = multi.group(1).strip()
        if "," in inner:
            for part in re.split(r",\s*", inner):
                part = part.strip()
                if re.fullmatch(r"[A-Z0-9-]+", part):
                    return account_name, part

    title_code = extract_account_code_from_title(text)
    if title_code:
        return account_name, title_code

    return account_name, ""


def client_chart_label(
    name: str,
    code: str = "",
    *,
    max_len: int = 28,
    code_only: bool = False,
    query_id: str = "",
) -> str:
    """Chart label: full 'Account Name (CODE)' or account code only when code_only=True."""
    account_name, parsed_code = parse_client_name(name)
    code = (code or parsed_code).strip()
    if code_only:
        if code:
            return code
        if account_name:
            return account_name[:max_len]
        return (query_id or "Unknown")[:max_len]
    if not code:
        return (account_name[:max_len] if account_name else "Unknown")
    if not account_name:
        return code
    suffix = f" ({code})"
    budget = max_len - len(suffix)
    if budget <= 0:
        return code
    if len(account_name) <= budget:
        return account_name + suffix
    return account_name[: budget - 1].rstrip() + "…" + suffix


def parse_period_dates(period_label: str) -> tuple[str | None, str | None]:
    """Best-effort parse from labels like 06.15.25 - 06.15.26."""
    match = re.search(
        r"(\d{2})\.(\d{2})\.(\d{2})\s*[-–]\s*(\d{2})\.(\d{2})\.(\d{2})",
        period_label or "",
    )
    if not match:
        return None, None
    m1, d1, y1, m2, d2, y2 = match.groups()
    return (
        f"20{y1}-{m1}-{d1}",
        f"20{y2}-{m2}-{d2}",
    )


def issue_enrichment(issue: dict[str, str]) -> dict[str, Any]:
    rh = resolution_hours(issue)
    ad = age_days(issue)
    return {
        **issue,
        "is_open": is_open(issue.get("status", "")),
        "is_high_priority": is_high_priority(issue.get("priority", "")),
        "resolution_hours": round(rh, 1) if rh is not None else None,
        "age_days": round(ad, 1) if ad is not None else None,
    }


def compute_portfolio_metrics(
    issues: list[dict[str, str]],
    analysis: AnalysisResult | None,
) -> dict[str, Any]:
    if not issues:
        return {}

    open_count = sum(1 for i in issues if is_open(i.get("status", "")))
    closed_count = len(issues) - open_count
    high_pri = sum(1 for i in issues if is_high_priority(i.get("priority", "")))

    res_hours = [h for i in issues if (h := resolution_hours(i)) is not None]
    open_ages = [a for i in issues if (a := age_days(i)) is not None]

    res_hours.sort()
    median_res = res_hours[len(res_hours) // 2] if res_hours else 0
    mean_res = sum(res_hours) / len(res_hours) if res_hours else 0
    pct_24 = round(100 * sum(1 for h in res_hours if h > 24) / len(res_hours), 1) if res_hours else 0
    pct_72 = round(100 * sum(1 for h in res_hours if h > 72) / len(res_hours), 1) if res_hours else 0

    monthly: Counter[str] = Counter()
    dow: Counter[str] = Counter()
    for issue in issues:
        created = parse_dt(issue.get("created", ""))
        if created:
            monthly[created.strftime("%Y-%m")] += 1
            dow[created.strftime("%A")] += 1

    assignee_counts: Counter[str] = Counter()
    for issue in issues:
        name = (issue.get("assignee") or "Unassigned").strip()
        assignee_counts[name] += 1

    long_running = [
        i for i in issues
        if (h := resolution_hours(i)) is not None and h > 72
    ]
    stale_open = [i for i in issues if (a := age_days(i)) is not None and a > 14]

    kpis = [
        {
            "id": "total",
            "label": "Total Issues",
            "value": len(issues),
            "sub": f"{len(issues):,} unique tickets",
            "tone": "neutral",
        },
        {
            "id": "open",
            "label": "Open Backlog",
            "value": open_count,
            "sub": f"{round(100 * open_count / len(issues), 1)}% of portfolio",
            "tone": "warn" if open_count > len(issues) * 0.15 else "good",
        },
        {
            "id": "high_priority",
            "label": "High / Critical",
            "value": high_pri,
            "sub": f"{round(100 * high_pri / len(issues), 1)}% of volume",
            "tone": "danger" if high_pri > len(issues) * 0.05 else "neutral",
        },
        {
            "id": "median_resolution",
            "label": "Median Resolution",
            "value": fmt_hours(median_res) if res_hours else "—",
            "sub": f"mean {fmt_hours(mean_res)}" if res_hours else "no resolved data",
            "tone": "warn" if median_res > 48 else "good",
            "is_text": True,
        },
        {
            "id": "over_72h",
            "label": "> 72 hr Resolution",
            "value": f"{pct_72}%",
            "sub": f"{len(long_running)} tickets",
            "tone": "danger" if pct_72 > 20 else "neutral",
            "is_text": True,
        },
        {
            "id": "stale_open",
            "label": "Open > 14 Days",
            "value": len(stale_open),
            "sub": "aging backlog risk",
            "tone": "danger" if stale_open else "good",
        },
    ]

    if analysis and analysis.tv_issue_count:
        kpis.append({
            "id": "tv_issues",
            "label": "TV / Entertainment",
            "value": analysis.tv_issue_count,
            "sub": "recurring client friction",
            "tone": "neutral",
        })

    return {
        "open_count": open_count,
        "closed_count": closed_count,
        "open_rate_pct": round(100 * open_count / len(issues), 1),
        "high_priority_count": high_pri,
        "median_resolution_hours": median_res,
        "mean_resolution_hours": mean_res,
        "pct_over_24h": pct_24,
        "pct_over_72h": pct_72,
        "avg_open_age_days": round(sum(open_ages) / len(open_ages), 1) if open_ages else 0,
        "kpis": kpis,
        "monthly_trend": [
            {"month": m, "count": c}
            for m, c in sorted(monthly.items())
        ],
        "day_of_week": [
            {"day": d, "count": dow[d]}
            for d in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            if dow[d]
        ],
        "assignees": [
            {"name": name, "count": count, "issue_keys": [
                i.get("key", "") for i in issues if (i.get("assignee") or "Unassigned").strip() == name
            ]}
            for name, count in assignee_counts.most_common(12)
        ],
        "long_running_keys": [i.get("key", "") for i in sorted(long_running, key=lambda x: resolution_hours(x) or 0, reverse=True)[:20]],
        "stale_open_keys": [i.get("key", "") for i in sorted(stale_open, key=lambda x: age_days(x) or 0, reverse=True)[:20]],
    }


def compute_client_insights(
    query_sections: list[dict[str, Any]],
    all_issues: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Per-query (client/account) leadership insights."""
    insights = []
    for q in query_sections:
        keys = q.get("issue_keys", [])
        issues = [all_issues[k] for k in keys if k in all_issues]
        if not issues:
            client_name, code = resolve_client_account_code(q.get("name", ""), q.get("jql", ""))
            insights.append({
                **q,
                "code": code,
                "client_name": client_name,
                "open_count": 0,
                "closed_count": 0,
                "high_priority": 0,
                "open_rate_pct": 0,
                "median_resolution_hours": 0,
                "top_theme": "",
                "risk": "low",
            })
            continue

        open_c = sum(1 for i in issues if i.get("is_open"))
        high = sum(1 for i in issues if i.get("is_high_priority"))
        rh = [i["resolution_hours"] for i in issues if i.get("resolution_hours") is not None]
        rh.sort()
        median = rh[len(rh) // 2] if rh else 0
        open_rate = round(100 * open_c / len(issues), 1)

        theme_counts: Counter[str] = Counter()
        for i in issues:
            for t in i.get("themes", []):
                theme_counts[t] += 1
        top_theme = theme_counts.most_common(1)[0][0] if theme_counts else ""

        risk = "low"
        if q["count"] >= 500 and open_rate > 20:
            risk = "high"
        elif q["count"] >= 200 or open_rate > 30 or high >= 10:
            risk = "medium"

        client_name, code = resolve_client_account_code(q.get("name", ""), q.get("jql", ""))

        insights.append({
            **q,
            "code": code,
            "client_name": client_name,
            "display_label": client_chart_label(q.get("name", ""), code, code_only=True, query_id=q.get("id", "")),
            "open_count": open_c,
            "closed_count": len(issues) - open_c,
            "high_priority": high,
            "open_rate_pct": open_rate,
            "median_resolution_hours": median,
            "median_resolution_label": fmt_hours(median) if rh else "—",
            "top_theme": top_theme,
            "risk": risk,
        })

    insights.sort(key=lambda x: x["count"], reverse=True)
    return insights


BEDLIST_COLUMNS = {
    "health_system": "Parent health system name",
    "servedby": "Parent account / served-by code (e.g. BAY-E)",
    "facility_name": "Facility display name",
    "accountcode": "Facility account code",
    "count": "Licensed bed count for the facility",
}


def load_bed_index(csv_path: Path) -> dict[str, Any]:
    """Load bed counts indexed by servedby and facility accountcode."""
    by_servedby: Counter[str] = Counter()
    by_accountcode: Counter[str] = Counter()
    facility_to_servedby: dict[str, str] = {}
    health_system_by_servedby: dict[str, str] = {}

    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            servedby = (row.get("servedby") or "").strip().upper()
            accountcode = (row.get("accountcode") or "").strip().upper()
            try:
                count = int(str(row.get("count") or "0").strip())
            except ValueError:
                continue
            health = (row.get("health_system") or "").strip()
            if servedby:
                by_servedby[servedby] += count
                if health and servedby not in health_system_by_servedby:
                    health_system_by_servedby[servedby] = health
            if accountcode:
                by_accountcode[accountcode] += count
                if servedby:
                    facility_to_servedby[accountcode] = servedby

    return {
        "by_servedby": dict(by_servedby),
        "by_accountcode": dict(by_accountcode),
        "facility_to_servedby": facility_to_servedby,
        "health_system_by_servedby": health_system_by_servedby,
    }


def _jql_bracket_codes(jql: str) -> list[str]:
    codes: list[str] = []
    for match in _JQL_ACCOUNT_BRACKET_RE.finditer(jql or ""):
        bracket_code = match.group(2).strip().upper()
        if bracket_code and bracket_code != "N/A":
            codes.append(bracket_code)
    return codes


def _jql_prefix_codes(jql: str) -> list[str]:
    """Extract facility account codes from JQL Account filter values."""
    codes: list[str] = []
    for match in _JQL_ACCOUNT_BRACKET_RE.finditer(jql or ""):
        prefix_code = match.group(1).strip().upper()
        if prefix_code and prefix_code != "N/A":
            codes.append(prefix_code)
    return list(dict.fromkeys(codes))


def lookup_bed_count(code: str, jql: str, bed_index: dict[str, Any]) -> tuple[int | None, str]:
    """Resolve total beds for a client account code and optional JQL context."""
    code = (code or "").strip().upper()
    by_servedby = bed_index["by_servedby"]
    by_accountcode = bed_index["by_accountcode"]
    facility_to_servedby = bed_index["facility_to_servedby"]

    prefix_codes = _jql_prefix_codes(jql)
    if len(prefix_codes) > 1:
        prefix_sum = sum(by_accountcode.get(prefix, 0) for prefix in prefix_codes)
        prefix_hits = sum(1 for prefix in prefix_codes if prefix in by_accountcode)
        servedby_guess = by_servedby.get(code) if code else None
        if prefix_hits >= 2 and prefix_sum > 0 and (
            servedby_guess is None or prefix_sum > servedby_guess
        ):
            return prefix_sum, "jql_facilities"

    if code and code in by_servedby:
        return by_servedby[code], "servedby"
    if code and code in by_accountcode:
        return by_accountcode[code], "accountcode"

    jql_codes = _jql_bracket_codes(jql)
    if not jql_codes:
        return None, ""

    servedby_targets: set[str] = set()
    for facility_code in jql_codes:
        if facility_code in by_servedby:
            servedby_targets.add(facility_code)
        elif facility_code in facility_to_servedby:
            servedby_targets.add(facility_to_servedby[facility_code])

    if len(servedby_targets) == 1:
        servedby = next(iter(servedby_targets))
        return by_servedby.get(servedby), "jql_servedby"

    total = 0
    for facility_code in set(jql_codes):
        if facility_code in by_accountcode:
            total += by_accountcode[facility_code]
    if total > 0:
        return total, "jql_facilities"

    return None, ""


def attach_bed_counts(
    query_sections: list[dict[str, Any]],
    bed_index: dict[str, Any],
) -> dict[str, Any]:
    """Attach bed counts to client account queries and build ratio metadata."""
    rows: list[dict[str, Any]] = []
    matched = 0
    unmatched_codes: list[str] = []

    for query in query_sections:
        if not query.get("is_client_account"):
            continue
        code = (query.get("code") or "").strip()
        beds, method = lookup_bed_count(code, query.get("jql", ""), bed_index)
        query["bed_count"] = beds
        query["bed_match_method"] = method

        rows.append({
            "query_id": query.get("id", ""),
            "code": code,
            "client_name": query.get("client_name", ""),
            "name": query.get("name", ""),
            "bed_count": beds,
            "bed_match_method": method,
        })
        if beds:
            matched += 1
        elif code:
            unmatched_codes.append(code)

    return {
        "column_mapping": BEDLIST_COLUMNS,
        "by_servedby": bed_index["by_servedby"],
        "by_accountcode": bed_index["by_accountcode"],
        "matched_clients": matched,
        "total_client_accounts": len(rows),
        "unmatched_codes": sorted(set(unmatched_codes)),
        "clients": rows,
    }


def enrich_client_insights_with_beds(
    client_insights: list[dict[str, Any]],
    bed_counts: dict[str, Any],
) -> None:
    """Copy bed counts from query metadata onto client insight rows."""
    bed_by_query = {
        row["query_id"]: row
        for row in bed_counts.get("clients", [])
        if row.get("query_id")
    }
    for insight in client_insights:
        row = bed_by_query.get(insight.get("id", ""), {})
        beds = row.get("bed_count")
        insight["bed_count"] = beds
        insight["bed_match_method"] = row.get("bed_match_method", "")
        count = insight.get("count", 0) or 0
        insight["issues_per_bed"] = round(count / beds, 4) if beds else None
        insight["tickets_per_100_beds"] = round(100 * count / beds, 2) if beds else None
