"""Multi-source report pipeline."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from jira_report.convert import publish_formats
from jira_report.generate_composite import generate_composite_report
from jira_report.report_profile import REPORTS_DIR, ReportProfile
from jira_report.sources import load_all_sources


def run_composite_pipeline(
    profile: ReportProfile,
    output_dir: Path | None = None,
    *,
    formats: set[str] | None = None,
    skip_jira: bool = False,
) -> dict[str, Path]:
    formats = formats or {"md", "docx"}
    out = output_dir or profile.output_dir()
    out.mkdir(parents=True, exist_ok=True)

    print(f"\n=== Building combined report: {profile.name} ===")
    sources = load_all_sources(
        profile,
        out,
        report_profile_path=REPORTS_DIR / f"{profile.slug}.json",
        skip_jira=skip_jira,
    )
    if not sources:
        raise RuntimeError("No sources loaded. Check your report profile.")

    markdown = generate_composite_report(profile, sources)
    md_path = out / "summary.md"
    md_path.write_text(markdown, encoding="utf-8")
    print(f"\n=== Publishing ===")
    print(f"  MD:   {md_path}")

    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_slug": profile.slug,
        "title": profile.title,
        "source_count": len(sources),
        "sources": [
            {
                "id": s.spec.id,
                "type": s.spec.type,
                "title": s.spec.title,
                "records": s.record_count,
                "data_path": str(s.data_path) if s.data_path else "",
            }
            for s in sources
        ],
    }
    meta_path = out / "meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    outputs = publish_formats(md_path, formats)
    return outputs
