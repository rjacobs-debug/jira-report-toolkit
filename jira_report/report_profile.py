"""Load multi-source report profiles."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jira_report.config import DEFAULT_JIRA_URL, DEFAULT_OUTPUT_DIR, TOOLKIT_ROOT

REPORTS_DIR = TOOLKIT_ROOT / "reports"


@dataclass
class SourceSpec:
    id: str
    type: str
    title: str
    description: str = ""
    jql: str = ""
    path: str = ""
    jira_url: str = DEFAULT_JIRA_URL
    include_comments: bool = True
    include_index: bool = True
    include_appendix: bool = False
    max_table_rows: int = 50
    analyze_as: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceSpec:
        source_id = data.get("id") or slugify(data.get("title", "source"))
        return cls(
            id=source_id,
            type=data["type"],
            title=data.get("title", source_id),
            description=data.get("description", ""),
            jql=data.get("jql", ""),
            path=data.get("path", ""),
            jira_url=data.get("jira_url", DEFAULT_JIRA_URL),
            include_comments=data.get("include_comments", True),
            include_index=data.get("include_index", True),
            include_appendix=data.get("include_appendix", False),
            max_table_rows=int(data.get("max_table_rows", 50)),
            analyze_as=data.get("analyze_as", ""),
        )


@dataclass
class ReportProfile:
    name: str
    slug: str
    title: str
    account_label: str = ""
    description: str = ""
    sources: list[SourceSpec] = field(default_factory=list)
    include_combined_analysis: bool = True
    include_combined_index: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, path: Path | None = None) -> ReportProfile:
        slug = data.get("slug") or (path.stem if path else "combined-report")
        sources = [SourceSpec.from_dict(item) for item in data.get("sources", [])]
        return cls(
            name=data.get("name", slug),
            slug=slug,
            title=data.get("title", f"{data.get('name', slug)} — Combined Report"),
            account_label=data.get("account_label", ""),
            description=data.get("description", ""),
            sources=sources,
            include_combined_analysis=data.get("include_combined_analysis", True),
            include_combined_index=data.get("include_combined_index", True),
        )

    def output_dir(self, base: Path | None = None) -> Path:
        root = base or DEFAULT_OUTPUT_DIR
        return root / self.slug


def slugify(text: str) -> str:
    import re

    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "source"


def resolve_path(path_str: str, report_path: Path) -> Path:
    if not path_str:
        raise ValueError("Source path is required for csv/markdown sources")

    raw = Path(path_str)
    if raw.is_absolute():
        if raw.exists():
            return raw.resolve()
        raise FileNotFoundError(f"File not found: {raw}")

    candidates = [
        report_path.parent / raw,
        TOOLKIT_ROOT / raw,
        TOOLKIT_ROOT.parent / raw,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    raise FileNotFoundError(
        f"File not found: {path_str}\n"
        f"Tried: {', '.join(str(c) for c in candidates)}"
    )


def list_reports() -> list[ReportProfile]:
    profiles: list[ReportProfile] = []
    if not REPORTS_DIR.exists():
        return profiles
    for path in sorted(REPORTS_DIR.glob("*.json")):
        if path.name.startswith("_"):
            continue
        profiles.append(load_report(path.stem))
    return profiles


def load_report(slug: str) -> ReportProfile:
    path = REPORTS_DIR / f"{slug}.json"
    if not path.exists():
        available = [p.stem for p in REPORTS_DIR.glob("*.json") if not p.name.startswith("_")]
        raise FileNotFoundError(
            f"Report profile '{slug}' not found.\n"
            f"Available: {', '.join(available) or '(none)'}\n"
            f"Create one from reports/_template.json"
        )
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    return ReportProfile.from_dict(data, path=path)
