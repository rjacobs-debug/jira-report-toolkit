"""Discover and classify supplemental CSV files under data/."""

from __future__ import annotations

import csv
import re
from pathlib import Path

from jira_report.config import TOOLKIT_ROOT

DATA_DIR = TOOLKIT_ROOT / "data"

# Auto-pick patterns for --with-data (newest mtime wins).
_AUTO_CSV_GLOBS = ("query_*.csv", "queue_*.csv")

_FACILITY_COLUMNS = {"accountcode", "count"}
_JIRA_COLUMNS = {"key", "summary"}


def peek_csv_columns(path: Path) -> list[str]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        return [c.strip() for c in (reader.fieldnames or []) if c and c.strip()]


def classify_csv_kind(path: Path) -> str:
    """Return 'jira', 'facility', or 'other' based on header columns."""
    columns = {c.lower() for c in peek_csv_columns(path)}
    if _JIRA_COLUMNS.issubset(columns):
        return "jira"
    if _FACILITY_COLUMNS.issubset(columns):
        return "facility"
    return "other"


def find_latest_data_csv(data_dir: Path | None = None) -> Path | None:
    """Newest matching query_*/queue_*.csv under data/, excluding bedlist.csv."""
    root = data_dir or DATA_DIR
    if not root.is_dir():
        return None

    candidates: list[Path] = []
    for pattern in _AUTO_CSV_GLOBS:
        candidates.extend(root.glob(pattern))

    files = [
        p for p in candidates
        if p.is_file() and p.name.lower() != "bedlist.csv"
    ]
    if not files:
        return None
    return max(files, key=lambda p: p.stat().st_mtime)


def resolve_data_csv_path(path_str: str) -> Path:
    """Resolve a user-supplied CSV path relative to cwd, toolkit root, or data/."""
    raw = Path(path_str).expanduser()
    candidates = [
        raw if raw.is_absolute() else None,
        Path.cwd() / raw,
        TOOLKIT_ROOT / raw,
        DATA_DIR / raw.name,
        DATA_DIR / raw,
    ]
    seen: set[str] = set()
    for candidate in candidates:
        if candidate is None:
            continue
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_file():
            return candidate.resolve()

    raise FileNotFoundError(
        f"CSV not found: {path_str}\n"
        f"Looked under the current directory, toolkit root, and data/.\n"
        f"Place exports in data/ (e.g. data/query_1-2026-07-20_100058.csv) "
        f"or pass an absolute path."
    )


def facility_csv_display_name(path: Path) -> str:
    stem = path.stem
    nice = re.sub(r"[_-]+", " ", stem).strip()
    return f"Facility data ({nice})" if nice else "Facility data"
