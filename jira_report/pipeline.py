"""End-to-end report pipeline: export → analyze → publish."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from jira_report.analyze import analyze_issues, load_issues
from jira_report.config import QueryProfile
from jira_report.convert import publish_formats
from jira_report.export import export_issues
from jira_report.generate_markdown import generate_report


def write_meta(
    output_dir: Path,
    *,
    profile: QueryProfile | None = None,
    jql: str = "",
    source: str = "export",
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "query_name": profile.name if profile else "",
        "slug": profile.slug if profile else output_dir.name,
        "title": profile.title if profile else "",
        "jql": jql or (profile.jql if profile else ""),
        "account_label": profile.account_label if profile else "",
    }
    path = output_dir / "meta.json"
    with path.open("w", encoding="utf-8") as handle:
        json.dump(meta, handle, indent=2)
        handle.write("\n")
    return path


def build_report_from_csv(
    csv_path: Path,
    output_dir: Path,
    *,
    title: str,
    account_label: str = "",
    jql: str = "",
    formats: set[str] | None = None,
) -> dict[str, Path]:
    formats = formats or {"md", "pdf", "docx"}
    output_dir.mkdir(parents=True, exist_ok=True)

    issues = load_issues(csv_path)
    analysis = analyze_issues(issues)
    markdown = generate_report(
        analysis,
        title=title,
        account_label=account_label,
        jql=jql,
        source_file=csv_path.name,
        issues=issues,
    )

    md_path = output_dir / "summary.md"
    md_path.write_text(markdown, encoding="utf-8")
    print(f"  MD:   {md_path}")

    outputs = publish_formats(md_path, formats)
    return outputs


def run_full_pipeline(
    profile: QueryProfile,
    output_dir: Path | None = None,
    *,
    formats: set[str] | None = None,
    skip_export: bool = False,
    csv_path: Path | None = None,
) -> dict[str, Path]:
    """Export from Jira (unless skip_export), analyze, and publish report."""
    formats = formats or {"md", "pdf", "docx"}
    out = output_dir or profile.output_dir()
    out.mkdir(parents=True, exist_ok=True)

    if skip_export:
        if csv_path is None:
            csv_path = out / "issues.csv"
        if not csv_path.exists():
            raise FileNotFoundError(f"CSV not found: {csv_path}")
        print(f"Using existing CSV: {csv_path}")
        jql = profile.jql
    else:
        print(f"\n=== Exporting: {profile.name} ===")
        csv_path, _, _ = export_issues(
            jql=profile.jql,
            output_dir=out,
            jira_url=profile.jira_url,
            include_comments=profile.include_comments,
            query_name=profile.name,
        )
        jql = profile.jql

    write_meta(out, profile=profile, jql=jql, source="jira-export" if not skip_export else "csv")

    print(f"\n=== Analyzing {csv_path.name} ===")
    print(f"\n=== Publishing report ===")
    return build_report_from_csv(
        csv_path,
        out,
        title=profile.title,
        account_label=profile.account_label,
        jql=jql,
        formats=formats,
    )
