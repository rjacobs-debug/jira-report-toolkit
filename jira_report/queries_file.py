"""Plain-text .queries file format — easier than JSON for JQL input."""

from __future__ import annotations

import re
from pathlib import Path

from jira_report.leadership_input import LeadershipInput, QueryInput

SECTION_RE = re.compile(r"^---\s*(.+?)\s*---\s*$")
# Tolerate common typos: --- Name -- or --- Name (no closing dashes)
SECTION_RELAXED_RE = re.compile(r"^---\s*(.+?)\s*--?\s*$")
HEADER_RE = re.compile(r"^([a-zA-Z_][\w.]*)\s*:\s*(.*)$")


def parse_section_header(line: str) -> str | None:
    """Return query name if line is a section header, else None."""
    stripped = line.strip()
    if not stripped.startswith("---"):
        return None
    match = SECTION_RE.match(stripped) or SECTION_RELAXED_RE.match(stripped)
    if not match:
        return None
    name = match.group(1).strip()
    return name or None


def clean_jql_body(jql: str) -> str:
    """Remove accidental section-header lines left in JQL body."""
    cleaned: list[str] = []
    for line in jql.splitlines():
        if parse_section_header(line):
            continue
        cleaned.append(line)
    return "\n".join(cleaned).strip()


def validate_jql(jql: str, query_name: str) -> None:
    if "---" in jql:
        raise ValueError(
            f"Query '{query_name}' contains '---' which looks like a section header.\n"
            f"Each query section must use the format:  --- Query Name ---\n"
            f"(with three dashes on BOTH sides)\n\n"
            f"Problematic JQL:\n{jql[:400]}..."
        )


def parse_queries_text(text: str) -> LeadershipInput:
    lines = text.splitlines()
    header_lines: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    current_name: str | None = None
    current_body: list[str] = []

    for line in lines:
        section_name = parse_section_header(line)
        if section_name:
            if current_name is not None:
                sections.append((current_name, current_body))
            current_name = section_name
            current_body = []
            continue

        if current_name is None:
            header_lines.append(line)
        else:
            current_body.append(line)

    if current_name is not None:
        sections.append((current_name, current_body))

    title = "Leadership Support Report"
    period_label = ""
    period_start = ""
    period_end = ""
    account_label = "Support Leadership"
    prior_period: dict[str, int | float] = {}

    for line in header_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = HEADER_RE.match(stripped)
        if not match:
            continue
        key, value = match.group(1).strip().lower(), match.group(2).strip()
        if key == "title":
            title = value
        elif key in {"period", "period_label"}:
            period_label = value
        elif key == "period_start":
            period_start = value
        elif key == "period_end":
            period_end = value
        elif key in {"account", "account_label"}:
            account_label = value
        elif key.startswith("prior."):
            prior_key = key.split(".", 1)[1]
            try:
                prior_period[prior_key] = int(value)
            except ValueError:
                try:
                    prior_period[prior_key] = float(value)
                except ValueError:
                    prior_period[prior_key] = value  # type: ignore[assignment]

    queries: list[QueryInput] = []
    for name, body_lines in sections:
        jql = clean_jql_body("\n".join(body_lines).strip())
        if not jql:
            raise ValueError(f"Query '{name}' has no JQL body")
        validate_jql(jql, name)
        queries.append(QueryInput(name=name, jql=jql))

    if not queries:
        raise ValueError(
            "No queries found. Add sections like:\n\n"
            "--- Created Issues ---\n"
            "project = MSO AND created >= -2w\n"
        )

    return LeadershipInput(
        title=title,
        period_label=period_label,
        period_start=period_start,
        period_end=period_end,
        account_label=account_label,
        queries=queries,
        prior_period=prior_period,
    )


def format_queries_file(inp: LeadershipInput) -> str:
    lines = [
        "# Leadership report queries — edit and run:",
        "#   ./run leadership my-report.queries",
        "",
        f"title: {inp.title}",
    ]
    if inp.period_label:
        lines.append(f"period: {inp.period_label}")
    if inp.period_start:
        lines.append(f"period_start: {inp.period_start}")
    if inp.period_end:
        lines.append(f"period_end: {inp.period_end}")
    if inp.account_label and inp.account_label != "Support Leadership":
        lines.append(f"account: {inp.account_label}")

    for key, value in inp.prior_period.items():
        lines.append(f"prior.{key}: {value}")

    lines.append("")
    for query in inp.queries:
        lines.extend([f"--- {query.name} ---", query.jql, ""])

    return "\n".join(lines).rstrip() + "\n"


def load_queries_file(path: Path) -> LeadershipInput:
    return parse_queries_text(path.read_text(encoding="utf-8"))


def save_queries_file(path: Path, inp: LeadershipInput) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_queries_file(inp), encoding="utf-8")


def is_queries_file(path: Path) -> bool:
    # Filenames may have accidental trailing spaces (macOS / Finder quirks).
    name = path.name.strip().lower()
    return name.endswith(".queries") or name.endswith(".query")


def load_leadership_input(path: Path) -> LeadershipInput:
    name = path.name.strip()
    suffix = Path(name).suffix.lower()
    if suffix == ".json":
        from jira_report.leadership_input import load_leadership_file
        return load_leadership_file(path)
    if is_queries_file(path):
        return load_queries_file(path)
    raise ValueError(
        f"Unsupported file type: {path.suffix!r}\n"
        "Use .queries (recommended) or .json"
    )


def save_leadership_input(path: Path, inp: LeadershipInput) -> None:
    if path.suffix.lower() == ".json":
        from jira_report.leadership_input import save_leadership_file
        save_leadership_file(path, inp)
    else:
        if path.suffix.lower() not in {".queries", ".query"}:
            path = path.with_suffix(".queries")
        save_queries_file(path, inp)


TEMPLATE = """# Leadership report — add your JQL below, then run:
#   ./run leadership FILENAME.queries
#
# Instructions: new queries/HOW-TO-RUN-A-NEW-REPORT.txt

title: Leadership Support Report
period: 04.24.26 - 05.07.26

--- Created Issues ---
project = MSO AND issuetype = Issue AND created >= "2026-04-24" AND created <= "2026-05-07"

--- Resolved Issues ---
project = MSO AND issuetype = Issue AND status = Closed AND resolved >= "2026-04-24" AND resolved <= "2026-05-07"

--- Open Backlog ---
project = MSO AND issuetype = Issue AND status != Closed

--- High Severity ---
project = MSO AND priority in (Blocker, Critical, Highest, High) AND created >= "2026-04-24"
"""


def create_queries_template(path: Path, *, overwrite: bool = False) -> Path:
    if path.exists() and not overwrite:
        raise FileExistsError(f"File already exists: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TEMPLATE, encoding="utf-8")
    return path
