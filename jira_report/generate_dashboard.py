"""Generate interactive leadership HTML dashboard with issue drill-down."""

from __future__ import annotations

import html
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jira_report.brief_analyze import BriefAnalysis
from jira_report.brief_profile import BriefProfile
from jira_report.dashboard_metrics import (
    attach_bed_counts,
    compute_client_insights,
    compute_portfolio_metrics,
    enrich_client_insights_with_beds,
    extract_jql_date_range,
    is_client_account_query,
    issue_enrichment,
    load_bed_index,
    parse_period_dates,
    resolve_client_account_code,
)
from jira_report.issue_assessment import assess_issue
from jira_report.ticket_product import PRODUCT_FIELD_ID, custom_field_value, ticket_product
from jira_report.config import DEFAULT_BEDLIST_PATH
from jira_report.sources import LoadedSource

TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "leadership_dashboard.html"


def _build_assessed_themes(issues_map: dict[str, dict[str, Any]], *, limit: int = 20) -> list[dict[str, Any]]:
    """Group tickets by assessed theme from full-context analysis."""
    counts: Counter[str] = Counter()
    keys_by_theme: dict[str, list[str]] = defaultdict(list)
    examples: dict[str, list[str]] = defaultdict(list)

    for key, issue in issues_map.items():
        theme = issue.get("theme") or (issue.get("themes") or ["General Support"])[0]
        counts[theme] += 1
        keys_by_theme[theme].append(key)
        assessed = (issue.get("assessed_issue") or "").strip()
        if assessed and assessed not in examples[theme]:
            examples[theme].append(assessed)

    total = len(issues_map) or 1
    ranked = counts.most_common(limit)
    return [
        {
            "name": theme,
            "count": count,
            "pct": round(100 * count / total, 1),
            "issue_keys": keys_by_theme[theme],
            "examples": examples[theme][:5],
        }
        for theme, count in ranked
    ]


def _build_assessed_issue_list(issues_map: dict[str, dict[str, Any]], *, limit: int = 25) -> list[dict[str, Any]]:
    """Frequent assessed issue statements across the portfolio."""
    counts: Counter[str] = Counter()
    keys_by_text: dict[str, list[str]] = defaultdict(list)
    themes_by_text: dict[str, str] = {}

    for key, issue in issues_map.items():
        text = (issue.get("assessed_issue") or "").strip()
        if not text:
            continue
        counts[text] += 1
        keys_by_text[text].append(key)
        themes_by_text[text] = issue.get("theme") or ""

    total = len(issues_map) or 1
    return [
        {
            "name": text,
            "theme": themes_by_text[text],
            "count": count,
            "pct": round(100 * count / total, 1),
            "issue_keys": keys_by_text[text],
        }
        for text, count in counts.most_common(limit)
    ]


def _build_summary_themes(issues_map: dict[str, dict[str, Any]], *, limit: int = 20) -> list[dict[str, Any]]:
    """Group themes by exact Jira summary text — one bar per real ticket subject."""
    counts: dict[str, int] = {}
    keys_by_summary: dict[str, list[str]] = defaultdict(list)
    for key, issue in issues_map.items():
        summary = (issue.get("summary") or "").strip()
        if not summary:
            continue
        counts[summary] = counts.get(summary, 0) + 1
        keys_by_summary[summary].append(key)

    total = len(issues_map) or 1
    ranked = sorted(counts.items(), key=lambda x: x[1], reverse=True)[:limit]
    return [
        {
            "name": summary,
            "count": count,
            "pct": round(100 * count / total, 1),
            "issue_keys": keys_by_summary[summary],
        }
        for summary, count in ranked
    ]


def _build_category_themes(issues_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """High-level categories from ticket summary, labels, and issue type."""
    counts: Counter[str] = Counter()
    keys_by_theme: dict[str, list[str]] = defaultdict(list)
    for key, issue in issues_map.items():
        theme = (issue.get("themes") or ["Other / Uncategorized"])[0]
        counts[theme] += 1
        keys_by_theme[theme].append(key)

    total = len(issues_map) or 1
    return [
        {
            "name": name,
            "count": count,
            "pct": round(100 * count / total, 1),
            "issue_keys": keys_by_theme[name],
        }
        for name, count in counts.most_common()
    ]


def _product_metrics(analysis: BriefAnalysis, query_sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    metrics = [
        {
            "key": m.key,
            "label": m.label,
            "current": m.current,
            "delta": m.delta,
            "query_id": m.source_title,
        }
        for m in analysis.product_metrics
    ]
    known = {m["label"] for m in metrics}
    for q in query_sections:
        if q["name"] not in known:
            metrics.append({
                "key": q["id"],
                "label": q["name"],
                "current": q["count"],
                "delta": "",
                "query_id": q["name"],
            })
    return metrics


def _issue_payload(issue: dict[str, str]) -> dict[str, Any]:
    assessment = assess_issue(issue)
    product = ticket_product(issue)
    base = {
        "key": issue.get("key", ""),
        "summary": issue.get("summary", ""),
        "description": (issue.get("description") or "")[:4000],
        "status": issue.get("status", ""),
        "priority": issue.get("priority", ""),
        "resolution": issue.get("resolution", ""),
        "assignee": issue.get("assignee", ""),
        "reporter": issue.get("reporter", ""),
        "created": (issue.get("created") or "")[:19],
        "resolved": (issue.get("resolved") or "")[:19],
        "labels": issue.get("labels", ""),
        "components": issue.get("components", ""),
        "themes": [assessment.theme],
        "theme": assessment.theme,
        "product": product,
        "assessed_issue": assessment.assessed_issue,
        "theme_evidence": assessment.evidence,
        "theme_confidence": assessment.confidence,
        "comment_count": issue.get("comment_count", "0"),
        "comments_preview": (issue.get("comments") or "")[:2000],
    }
    return issue_enrichment(base)


def build_dashboard_data(
    profile: BriefProfile,
    sources: list[LoadedSource],
    analysis: BriefAnalysis,
) -> dict[str, Any]:
    query_sections = []
    all_issues_map: dict[str, dict[str, Any]] = {}
    issue_query_ids: dict[str, list[str]] = defaultdict(list)

    period_from, period_to = parse_period_dates(profile.period_label)

    facility_source: LoadedSource | None = None
    for loaded in sources:
        role = getattr(loaded.spec, "role", "") or ""
        cols = {c.lower() for c in (loaded.csv_columns or [])}
        if role == "facility_counts" or (
            loaded.spec.type == "csv"
            and not loaded.issues
            and "accountcode" in cols
            and "count" in cols
        ):
            facility_source = loaded
            continue

        issues_payload = [_issue_payload(issue) for issue in loaded.issues]
        q_from, q_to = extract_jql_date_range(loaded.spec.jql)
        for item in issues_payload:
            if item["key"]:
                all_issues_map[item["key"]] = item
                issue_query_ids[item["key"]].append(loaded.spec.id)

        client_name, account_code = resolve_client_account_code(loaded.spec.title, loaded.spec.jql)
        query_sections.append({
            "id": loaded.spec.id,
            "name": loaded.spec.title,
            "jql": loaded.spec.jql,
            "count": len(issues_payload),
            "issue_keys": [i["key"] for i in issues_payload if i["key"]],
            "date_from": q_from or period_from,
            "date_to": q_to or period_to,
            "is_client_account": is_client_account_query(loaded.spec.title, loaded.spec.jql),
            "code": account_code,
            "client_name": client_name,
        })

    unique_issues = list(all_issues_map.values())
    portfolio = compute_portfolio_metrics(
        unique_issues,
        analysis.combined,
    )
    client_insights = compute_client_insights(query_sections, all_issues_map)

    bed_counts: dict[str, Any] = {}
    bedlist_path = DEFAULT_BEDLIST_PATH
    if facility_source and facility_source.data_path and facility_source.data_path.exists():
        bedlist_path = facility_source.data_path
    if bedlist_path.exists():
        bed_index = load_bed_index(bedlist_path)
        bed_counts = attach_bed_counts(query_sections, bed_index)
        try:
            bed_counts["source_file"] = str(bedlist_path.relative_to(bedlist_path.parent.parent))
        except ValueError:
            bed_counts["source_file"] = str(bedlist_path)
        enrich_client_insights_with_beds(client_insights, bed_counts)

    themes = _build_assessed_themes(all_issues_map)
    assessed_issues = _build_assessed_issue_list(all_issues_map)
    theme_categories = themes  # legacy field name for charts

    priorities = []
    if analysis.combined:
        for name, count in sorted(
            analysis.combined.priority_counts.items(),
            key=lambda x: x[1],
            reverse=True,
        ):
            prio_keys = [
                key for key, issue in all_issues_map.items()
                if issue.get("priority") == name
            ]
            priorities.append({"name": name, "count": count, "issue_keys": prio_keys})

    statuses = []
    if analysis.combined:
        for name, count in sorted(
            analysis.combined.status_counts.items(),
            key=lambda x: x[1],
            reverse=True,
        ):
            status_keys = [
                key for key, issue in all_issues_map.items()
                if issue.get("status") == name
            ]
            statuses.append({"name": name, "count": count, "issue_keys": status_keys})

    return {
        "title": profile.title,
        "period": profile.period_display(),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "executive_summary": analysis.executive_summary,
        "product_metrics": _product_metrics(analysis, query_sections),
        "recommendations": [
            {"title": r.title, "detail": r.detail, "priority": r.priority}
            for r in analysis.recommendations
        ],
        "queries": query_sections,
        "client_insights": client_insights,
        "bed_counts": bed_counts,
        "portfolio": portfolio,
        "themes": themes,
        "assessed_issues": assessed_issues,
        "theme_categories": theme_categories,
        "priorities": priorities,
        "statuses": statuses,
        "issues": all_issues_map,
        "issue_query_ids": issue_query_ids,
        "date_defaults": {
            "from": period_from,
            "to": period_to,
        },
        "totals": {
            "unique_issues": len(all_issues_map),
            "queries": len(query_sections),
            "total_query_volume": sum(q["count"] for q in query_sections),
        },
    }


def _json_for_script(data: dict[str, Any]) -> str:
    """Serialize dashboard data safely for embedding in a <script> tag."""
    payload = json.dumps(data, ensure_ascii=False)
    # Prevent script termination and JS line-terminator parse errors in string literals.
    return (
        payload.replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def generate_dashboard_html(data: dict[str, Any]) -> str:
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    title = html.escape(data.get("title", "Leadership Report"))
    period = html.escape(data.get("period", ""))
    payload = _json_for_script(data)
    return (
        template.replace("__TITLE__", title)
        .replace("__PERIOD__", period)
        .replace("__DATA_JSON__", payload)
    )


def _backfill_ticket_products(rows: list[dict[str, str]], jira_url: str) -> None:
    """Load Product Name from Jira when cached CSV rows lack the product column."""
    if not rows:
        return
    if any((row.get("product") or "").strip() for row in rows):
        return
    try:
        from jira_report.config import DEFAULT_JIRA_URL
        from jira_report.export import get_token, jira_get, validate_url

        token = get_token()
        base = validate_url(jira_url or DEFAULT_JIRA_URL)
    except RuntimeError:
        return

    keys = [row["key"] for row in rows if row.get("key")]
    product_by_key: dict[str, str] = {}
    chunk_size = 50
    for start in range(0, len(keys), chunk_size):
        chunk = keys[start : start + chunk_size]
        jql = "key in (" + ",".join(chunk) + ")"
        data = jira_get(
            f"{base}/rest/api/2/search",
            token,
            {
                "jql": jql,
                "maxResults": len(chunk),
                "fields": PRODUCT_FIELD_ID,
            },
        )
        for issue in data.get("issues", []):
            fields = issue.get("fields") or {}
            product_by_key[issue.get("key", "")] = custom_field_value(fields.get(PRODUCT_FIELD_ID))

    for row in rows:
        row["product"] = product_by_key.get(row.get("key", ""), "")


def build_dashboard(
    profile: BriefProfile,
    sources: list[LoadedSource],
    analysis: BriefAnalysis,
    output_path: Path,
) -> Path:
    data = build_dashboard_data(profile, sources, analysis)
    html_content = generate_dashboard_html(data)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html_content, encoding="utf-8")
    return output_path


def rebuild_dashboard_from_output(output_dir: Path) -> Path:
    """Regenerate dashboard HTML from cached sources in an output folder."""
    from jira_report.analyze import load_issues
    from jira_report.brief_analyze import analyze_brief
    from jira_report.brief_profile import BriefSourceSpec
    from jira_report.sources import LoadedSource

    queries_path = output_dir / "queries.json"
    if not queries_path.exists():
        raise FileNotFoundError(f"No queries.json in {output_dir}")

    meta = json.loads(queries_path.read_text(encoding="utf-8"))
    profile = BriefProfile(
        name=meta.get("title", "Leadership Report"),
        slug=meta.get("slug", output_dir.name),
        title=meta.get("title", "Leadership Report"),
        period_label=meta.get("period", ""),
        sources=[
            BriefSourceSpec(
                id=q["id"],
                type="jira",
                title=q["title"],
                jql=q.get("jql", ""),
                role="metric",
                metric_key=q["id"].replace("-", "_"),
                metric_label=q["title"],
            )
            for q in meta.get("queries", [])
        ],
    )

    sources: list[LoadedSource] = []
    unique_rows: dict[str, dict[str, str]] = {}
    pending_sources: list[tuple[Any, list[dict[str, str]], Path]] = []
    for q in meta.get("queries", []):
        source_id = q["id"]
        csv_path = output_dir / "sources" / source_id / "issues.csv"
        if not csv_path.exists():
            continue
        rows = load_issues(csv_path)
        for row in rows:
            if row.get("key"):
                unique_rows.setdefault(row["key"], row)
        spec = next(s for s in profile.sources if s.id == source_id)
        pending_sources.append((spec, rows, csv_path))

    from jira_report.config import DEFAULT_JIRA_URL
    _backfill_ticket_products(list(unique_rows.values()), DEFAULT_JIRA_URL)
    products = {key: row.get("product", "") for key, row in unique_rows.items()}
    for spec, rows, csv_path in pending_sources:
        for row in rows:
            key = row.get("key", "")
            if key in products:
                row["product"] = products[key]
        sources.append(LoadedSource(spec=spec, issues=rows, data_path=csv_path, record_count=len(rows)))

    analysis = analyze_brief(profile, sources)

    html_path = output_dir / "leadership-dashboard.html"
    from jira_report.enhance_dashboard_instance import (
        find_dashboard_html,
        is_loop_legacy_output,
        maybe_enhance_loop_dashboard,
    )

    if is_loop_legacy_output(output_dir):
        try:
            html_path = find_dashboard_html(output_dir)
        except FileNotFoundError:
            pass

    build_dashboard(profile, sources, analysis, html_path)

    enhanced = maybe_enhance_loop_dashboard(output_dir, html_path=html_path)
    result = enhanced or html_path

    if is_loop_legacy_output(output_dir):
        generic = output_dir / "leadership-dashboard.html"
        if generic.exists() and generic.resolve() != result.resolve():
            generic.unlink()

    return result
