"""Leadership report pipeline — JQL in, DOCX + interactive HTML out."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from jira_report.analyze import load_issues
from jira_report.brief_analyze import analyze_brief
from jira_report.brief_docx import build_brief_docx
from jira_report.brief_pipeline import generate_brief_markdown
from jira_report.brief_profile import BriefProfile
from jira_report.config import DEFAULT_OUTPUT_DIR
from jira_report.export import export_issues
from jira_report.generate_dashboard import build_dashboard
from jira_report.leadership_input import LeadershipInput, build_brief_profile
from jira_report.report_profile import resolve_path
from jira_report.sources import LoadedSource, load_csv_source


def export_query_sources(
    profile: BriefProfile,
    output_dir: Path,
    *,
    skip_jira: bool = False,
    profile_path: Path | None = None,
) -> list[LoadedSource]:
    loaded: list[LoadedSource] = []
    profile_path = profile_path or output_dir / "profile.json"

    for spec in profile.sources:
        print(f"\n=== Query: {spec.title} ===")

        if spec.type == "csv":
            loaded.append(load_csv_source(spec, profile_path, output_dir))
            print(f"  Loaded {loaded[-1].record_count} rows from CSV")
            continue

        if skip_jira:
            dest_dir = output_dir / "sources" / spec.id
            csv_path = dest_dir / "issues.csv"
            if not csv_path.exists():
                print(f"  Skipped — no cached data at {csv_path}")
                continue
            rows = load_issues(csv_path)
            loaded.append(LoadedSource(spec=spec, issues=rows, data_path=csv_path, record_count=len(rows)))
            print(f"  Loaded {len(rows)} cached issues")
            continue

        dest_dir = output_dir / "sources" / spec.id
        csv_path, _, rows = export_issues(
            jql=spec.jql,
            output_dir=dest_dir,
            jira_url=spec.jira_url,
            include_comments=spec.include_comments,
            query_name=spec.title,
        )
        loaded.append(LoadedSource(spec=spec, issues=rows, data_path=csv_path, record_count=len(rows)))
        if not rows:
            print(f"  Continuing — no tickets for this query in the selected period.")

    snapshot = {
        "slug": profile.slug,
        "title": profile.title,
        "period": profile.period_display(),
        "loaded_at": datetime.now(timezone.utc).isoformat(),
        "queries": [{"id": s.spec.id, "title": s.spec.title, "jql": s.spec.jql, "count": s.record_count} for s in loaded],
    }
    (output_dir / "queries.json").write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    return loaded


def run_leadership_pipeline(
    inp: LeadershipInput,
    output_dir: Path | None = None,
    *,
    skip_jira: bool = False,
    source_file: Path | None = None,
) -> dict[str, Path]:
    profile = build_brief_profile(inp)
    out = output_dir or (DEFAULT_OUTPUT_DIR / profile.slug)
    out.mkdir(parents=True, exist_ok=True)

    profile_path = source_file or (out / "profile.json")

    print(f"\n=== Leadership Report: {profile.title} ===")
    print(f"Period: {profile.period_display()}")
    print(f"Queries: {len(inp.queries)}")

    sources = export_query_sources(profile, out, skip_jira=skip_jira, profile_path=profile_path)
    if not sources:
        raise RuntimeError("No data loaded. Check JQL queries or run without --offline.")

    analysis = analyze_brief(profile, sources)

    md_path = out / "leadership-report.md"
    md_path.write_text(generate_brief_markdown(profile, analysis), encoding="utf-8")

    docx_path = out / "leadership-report.docx"
    build_brief_docx(profile, analysis, docx_path)

    html_path = out / "leadership-dashboard.html"
    build_dashboard(profile, sources, analysis, html_path)

    from jira_report.enhance_dashboard_instance import maybe_enhance_loop_dashboard

    queries_path = source_file if source_file and source_file.suffix == ".queries" else None
    enhanced_path = maybe_enhance_loop_dashboard(out, queries_path=queries_path)
    if enhanced_path:
        html_path = enhanced_path

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "leadership",
        "title": profile.title,
        "period": profile.period_display(),
        "query_count": len(sources),
        "unique_issues": len({i.get("key") for s in sources for i in s.issues if i.get("key")}),
        "outputs": {
            "docx": str(docx_path.name),
            "html": str(html_path.name),
            "markdown": str(md_path.name),
        },
    }
    meta_path = out / "meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    print(f"\n=== Done ===")
    print(f"  DOCX:  {docx_path}")
    print(f"  HTML:  {html_path}")
    print(f"\nOpen dashboard: open \"{html_path}\"")

    return {"docx": docx_path, "html": html_path, "md": md_path, "meta": meta_path}
