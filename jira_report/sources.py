"""Load data from multiple report source types."""

from __future__ import annotations

import csv
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jira_report.export import export_issues
from jira_report.report_profile import ReportProfile, SourceSpec, resolve_path


@dataclass
class LoadedSource:
    spec: SourceSpec
    issues: list[dict[str, str]] = field(default_factory=list)
    csv_rows: list[dict[str, str]] = field(default_factory=list)
    csv_columns: list[str] = field(default_factory=list)
    markdown: str = ""
    data_path: Path | None = None
    record_count: int = 0


def load_csv_source(spec: SourceSpec, report_path: Path, output_dir: Path) -> LoadedSource:
    source_path = resolve_path(spec.path, report_path)
    dest_dir = output_dir / "sources" / spec.id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / source_path.name
    if source_path.resolve() != dest_file.resolve():
        shutil.copy2(source_path, dest_file)

    with dest_file.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        rows = list(reader)

    loaded = LoadedSource(
        spec=spec,
        csv_rows=rows,
        csv_columns=list(columns),
        data_path=dest_file,
        record_count=len(rows),
    )

    if spec.analyze_as == "jira" or (spec.type == "csv" and "key" in columns and "summary" in columns):
        loaded.issues = rows
        print(f"  Loaded {len(rows)} Jira-style rows from {dest_file}")

    return loaded


def load_markdown_source(spec: SourceSpec, report_path: Path, output_dir: Path) -> LoadedSource:
    source_path = resolve_path(spec.path, report_path)
    text = source_path.read_text(encoding="utf-8")
    dest_dir = output_dir / "sources" / spec.id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / source_path.name
    dest_file.write_text(text, encoding="utf-8")

    return LoadedSource(
        spec=spec,
        markdown=text,
        data_path=dest_file,
        record_count=len(text.splitlines()),
    )


def load_jira_source(spec: SourceSpec, output_dir: Path) -> LoadedSource:
    if not spec.jql.strip():
        raise ValueError(f"Jira source '{spec.id}' is missing jql")

    dest_dir = output_dir / "sources" / spec.id
    csv_path, json_path, rows = export_issues(
        jql=spec.jql,
        output_dir=dest_dir,
        jira_url=spec.jira_url,
        include_comments=spec.include_comments,
        query_name=spec.title,
    )

    return LoadedSource(
        spec=spec,
        issues=rows,
        data_path=csv_path,
        record_count=len(rows),
    )


def load_all_sources(
    profile: ReportProfile,
    output_dir: Path,
    *,
    report_profile_path: Path,
    skip_jira: bool = False,
) -> list[LoadedSource]:
    report_profile_path = report_profile_path.resolve()
    snapshot_path = output_dir / "report-profile.json"
    snapshot_path.write_text(
        json.dumps(
            {
                "slug": profile.slug,
                "title": profile.title,
                "loaded_at": datetime.now(timezone.utc).isoformat(),
                "sources": [
                    {
                        "id": s.id,
                        "type": s.type,
                        "title": s.title,
                        "jql": s.jql,
                        "path": s.path,
                    }
                    for s in profile.sources
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    loaded: list[LoadedSource] = []
    for spec in profile.sources:
        print(f"\n=== Source: {spec.title} ({spec.type}) ===")
        if spec.type == "jira":
            if skip_jira:
                print("  Skipped (offline mode)")
                continue
            loaded.append(load_jira_source(spec, output_dir))
        elif spec.type == "csv":
            loaded.append(load_csv_source(spec, report_profile_path, output_dir))
            print(f"  Loaded {loaded[-1].record_count} rows from {loaded[-1].data_path}")
        elif spec.type == "markdown":
            loaded.append(load_markdown_source(spec, report_profile_path, output_dir))
            print(f"  Loaded markdown from {loaded[-1].data_path}")
        else:
            raise ValueError(f"Unknown source type: {spec.type}")
    return loaded
