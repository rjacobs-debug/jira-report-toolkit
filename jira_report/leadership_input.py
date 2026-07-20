"""Simple JQL-only input for leadership reports."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jira_report.brief_profile import BriefProfile, BriefSourceSpec
from jira_report.config import DEFAULT_JIRA_URL, TOOLKIT_ROOT

LEADERSHIP_DIR = TOOLKIT_ROOT / "new queries"


def queries_file_stem(path: Path) -> str:
    """Normalize .queries filename stem (handles accidental trailing spaces)."""
    name = path.name.strip()
    if name.lower().endswith(".query"):
        return Path(name).stem.lower()
    return Path(name).stem.lower()


def find_leadership_queries_file(slug: str) -> Path | None:
    """Case-insensitive lookup for a .queries file in new queries/."""
    target = slug.strip().lower()
    if not target or not LEADERSHIP_DIR.exists():
        return None
    for path in LEADERSHIP_DIR.iterdir():
        if not path.is_file():
            continue
        name = path.name.strip()
        if not (name.lower().endswith(".queries") or name.lower().endswith(".query")):
            continue
        if queries_file_stem(path) == target:
            return path
    return None


def list_leadership_query_files() -> list[Path]:
    if not LEADERSHIP_DIR.exists():
        return []
    files: list[Path] = []
    for path in sorted(LEADERSHIP_DIR.iterdir()):
        if not path.is_file():
            continue
        name = path.name.strip()
        if name.startswith("_"):
            continue
        if name.lower().endswith(".queries") or name.lower().endswith(".query"):
            files.append(path)
    return files


@dataclass
class QueryInput:
    name: str
    jql: str = ""
    source_type: str = "jira"
    path: str = ""
    analyze_as: str = ""
    role: str = "metric"


@dataclass
class LeadershipInput:
    title: str = "Leadership Support Report"
    period_label: str = ""
    period_start: str = ""
    period_end: str = ""
    account_label: str = "Support Leadership"
    queries: list[QueryInput] = field(default_factory=list)
    prior_period: dict[str, int | float] = field(default_factory=dict)

    def slug(self) -> str:
        if self.period_label:
            slug = re.sub(r"[^a-z0-9]+", "-", self.period_label.lower()).strip("-")
            if slug:
                return f"leadership-{slug[:40]}"
        from datetime import datetime
        return datetime.now().strftime("leadership-%Y%m%d-%H%M%S")


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or "query"


def parse_query_entry(entry: str | dict[str, Any], index: int) -> QueryInput:
    if isinstance(entry, str):
        return QueryInput(name=f"Query {index + 1}", jql=entry.strip())
    name = entry.get("name") or entry.get("title") or f"Query {index + 1}"
    source_type = entry.get("type", "jira")
    if source_type == "csv":
        path = entry.get("path", "").strip()
        if not path:
            raise ValueError(f"CSV query '{name}' is missing path")
        return QueryInput(name=name.strip(), source_type="csv", path=path)
    jql = entry.get("jql", "").strip()
    if not jql:
        raise ValueError(f"Query '{name}' is missing jql")
    return QueryInput(name=name.strip(), jql=jql)


def load_leadership_file(path: Path) -> LeadershipInput:
    data = json.loads(path.read_text(encoding="utf-8"))
    queries_raw = data.get("queries") or data.get("jql_queries") or []
    if not queries_raw:
        raise ValueError(f"No queries found in {path}. Add a 'queries' array.")

    queries = [parse_query_entry(entry, idx) for idx, entry in enumerate(queries_raw)]
    prior = data.get("prior_period") or {}
    return LeadershipInput(
        title=data.get("title", "Leadership Support Report"),
        period_label=data.get("period_label", ""),
        period_start=data.get("period_start", ""),
        period_end=data.get("period_end", ""),
        account_label=data.get("account_label", "Support Leadership"),
        queries=queries,
        prior_period={k: v for k, v in prior.items()},
    )


def save_leadership_file(path: Path, inp: LeadershipInput) -> None:
    payload = {
        "title": inp.title,
        "period_label": inp.period_label,
        "period_start": inp.period_start,
        "period_end": inp.period_end,
        "account_label": inp.account_label,
        "prior_period": inp.prior_period,
        "queries": [{"name": q.name, "jql": q.jql} for q in inp.queries],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _csv_source_defaults(query: QueryInput) -> tuple[str, str]:
    """Return (analyze_as, role) for a CSV query based on headers or explicit fields."""
    if query.analyze_as or query.role not in {"", "metric"}:
        analyze_as = query.analyze_as
        role = query.role or "metric"
        if query.source_type == "csv" and not analyze_as and role == "metric":
            # Legacy JSON CSV sources defaulted to jira analysis.
            analyze_as = "jira"
        return analyze_as, role

    if query.source_type != "csv" or not query.path:
        return "", query.role or "metric"

    from jira_report.data_csv import classify_csv_kind

    kind = classify_csv_kind(Path(query.path))
    if kind == "jira":
        return "jira", "metric"
    if kind == "facility":
        return "", "facility_counts"
    return "", "data"


def build_brief_profile(inp: LeadershipInput) -> BriefProfile:
    sources: list[BriefSourceSpec] = []
    for index, query in enumerate(inp.queries):
        source_id = slugify(query.name) or f"query-{index + 1}"
        metric_key = source_id.replace("-", "_")
        analyze_as, role = _csv_source_defaults(query)
        if query.source_type != "csv":
            analyze_as, role = "", query.role or "metric"
        sources.append(BriefSourceSpec(
            id=source_id,
            type=query.source_type,
            title=query.name,
            description=query.jql or query.path,
            jql=query.jql,
            path=query.path,
            jira_url=DEFAULT_JIRA_URL,
            include_comments=True,
            include_index=False,
            include_appendix=False,
            analyze_as=analyze_as,
            role=role,
            metric_key=metric_key,
            metric_label=query.name,
        ))

    return BriefProfile(
        name=inp.title,
        slug=inp.slug(),
        title=inp.title,
        period_start=inp.period_start,
        period_end=inp.period_end,
        period_label=inp.period_label,
        account_label=inp.account_label,
        description="Auto-generated leadership report from JQL queries.",
        sources=sources,
        prior_period=inp.prior_period,
        max_auto_headliners=5,
        max_red_accounts=0,
        headliners_manual=[],
    )


def _path_name_variants(path_str: str) -> list[str]:
    """Return path string variants (macOS may show ':' in filenames as '/')."""
    variants: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        if value and value not in seen:
            seen.add(value)
            variants.append(value)

    add(path_str.strip())
    if "/" in path_str:
        add(path_str.replace("/", ":"))
    if ":" in path_str:
        add(path_str.replace(":", "/"))

    base = Path(path_str).name
    if base != path_str:
        add(base)
        if "/" in base:
            add(base.replace("/", ":"))
        if ":" in base:
            add(base.replace(":", "/"))

    return variants


def resolve_leadership_path(path_str: str) -> Path:
    matched = find_leadership_queries_file(path_str)
    if matched is not None:
        return matched.resolve()

    candidates: list[Path] = []

    for variant in _path_name_variants(path_str):
        raw = Path(variant).expanduser()
        if raw.is_absolute():
            candidates.append(raw)

        name = raw.name if raw.suffix else variant
        stem = raw.stem if raw.suffix else variant

        candidates.extend([
            Path.cwd() / raw,
            LEADERSHIP_DIR / raw,
            LEADERSHIP_DIR / name,
            TOOLKIT_ROOT / raw,
            LEADERSHIP_DIR / f"{stem}.queries",
            LEADERSHIP_DIR / f"{name}.queries",
            Path.cwd() / f"{stem}.queries",
        ])

    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.exists():
            return candidate.resolve()

    available = sorted(p.name.strip() for p in list_leadership_query_files())
    hint = ""
    if available:
        hint = "\nAvailable query files in new queries/:\n  " + "\n  ".join(available)
    if "/" in path_str and ":" not in path_str:
        hint += (
            f"\n\nNote: If your filename contains a colon (e.g. May:June), "
            f"quote it or use:\n  ./run leadership \"{path_str.replace('/', ':')}\""
        )

    stem = Path(path_str).stem if Path(path_str).suffix else path_str
    raise FileNotFoundError(
        f"Query file not found: {path_str}\n"
        f"Looked in new queries/ and related paths.{hint}\n"
        f"Create one with: ./run leadership --init my-report"
    )


def run_interactive_wizard() -> LeadershipInput:
    print("\n" + "=" * 60)
    print("  Leadership Report Builder")
    print("  Enter your JQL queries — we'll build the report.")
    print("=" * 60 + "\n")

    title = input("Report title [Leadership Support Report]: ").strip()
    if not title:
        title = "Leadership Support Report"

    period_label = input("Period label (e.g. 04.24.26 - 05.07.26): ").strip()
    period_start = input("Period start date (YYYY-MM-DD, optional): ").strip()
    period_end = input("Period end date (YYYY-MM-DD, optional): ").strip()

    print("\nEnter JQL queries (blank name to finish):\n")
    queries: list[QueryInput] = []
    index = 1
    while True:
        name = input(f"  Query {index} name: ").strip()
        if not name:
            if queries:
                break
            print("  (At least one query is required.)")
            continue

        print("  Paste JQL (end with a blank line):")
        jql_lines: list[str] = []
        while True:
            line = input("  > ").strip()
            if not line and jql_lines:
                break
            if line:
                jql_lines.append(line)
            elif not jql_lines:
                continue
            else:
                break

        jql = " ".join(jql_lines).strip()
        if not jql:
            print("  JQL cannot be empty. Try again.")
            continue

        queries.append(QueryInput(name=name, jql=jql))
        index += 1

    save = input("\nSave queries for reuse? [y/N]: ").strip().lower()
    inp = LeadershipInput(
        title=title,
        period_label=period_label,
        period_start=period_start,
        period_end=period_end,
        queries=queries,
    )
    if save == "y":
        from jira_report.queries_file import save_queries_file
        LEADERSHIP_DIR.mkdir(parents=True, exist_ok=True)
        out_path = LEADERSHIP_DIR / f"{inp.slug()}.queries"
        save_queries_file(out_path, inp)
        print(f"\nSaved to: {out_path}")
        print(f"Rerun with: ./run leadership {out_path.name}")

    return inp
