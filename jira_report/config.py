"""Load saved JQL query profiles."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

TOOLKIT_ROOT = Path(__file__).resolve().parent.parent
QUERIES_DIR = TOOLKIT_ROOT / "queries"
DEFAULT_OUTPUT_DIR = TOOLKIT_ROOT / "outputs"
DEFAULT_BEDLIST_PATH = TOOLKIT_ROOT / "data" / "bedlist.csv"
DEFAULT_JIRA_URL = os.environ.get("JIRA_URL", "https://service.getwellnetwork.com").strip()


def resolve_output_dir(path_str: str) -> Path:
    """Resolve an output folder path without doubling outputs/outputs/."""
    raw = Path(path_str).expanduser()
    candidates: list[Path] = []

    if raw.is_absolute():
        candidates.append(raw)

    candidates.append(Path.cwd() / raw)
    candidates.append(DEFAULT_OUTPUT_DIR / raw.name)

    # User typed outputs/leadership-foo — map to toolkit outputs/, not outputs/outputs/
    if raw.parts and raw.parts[0] == "outputs":
        rest = Path(*raw.parts[1:]) if len(raw.parts) > 1 else Path(raw.name)
        candidates.append(DEFAULT_OUTPUT_DIR / rest)
    else:
        candidates.append(DEFAULT_OUTPUT_DIR / raw)

    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.exists():
            return candidate.resolve()

    raise FileNotFoundError(
        f"Output folder not found: {path_str}\n"
        f"Tried: {', '.join(str(c) for c in candidates)}\n"
        f"Example: ./run leadership --rebuild-html leadership-06-15-25-06-15-26"
    )


@dataclass
class QueryProfile:
    name: str
    slug: str
    title: str
    jql: str
    account_label: str = ""
    description: str = ""
    jira_url: str = DEFAULT_JIRA_URL
    include_comments: bool = True

    @classmethod
    def from_dict(cls, data: dict, *, path: Path | None = None) -> QueryProfile:
        slug = data.get("slug") or (path.stem if path else "report")
        return cls(
            name=data.get("name", slug),
            slug=slug,
            title=data.get("title", f"{data.get('name', slug)} — Issue Summary"),
            jql=data["jql"],
            account_label=data.get("account_label", ""),
            description=data.get("description", ""),
            jira_url=data.get("jira_url", DEFAULT_JIRA_URL),
            include_comments=data.get("include_comments", True),
        )

    def output_dir(self, base: Path | None = None) -> Path:
        root = base or DEFAULT_OUTPUT_DIR
        return root / self.slug


def list_queries() -> list[QueryProfile]:
    profiles: list[QueryProfile] = []
    if not QUERIES_DIR.exists():
        return profiles
    for path in sorted(QUERIES_DIR.glob("*.json")):
        if path.name.startswith("_"):
            continue
        profiles.append(load_query(path.stem))
    return profiles


def load_query(slug: str) -> QueryProfile:
    path = QUERIES_DIR / f"{slug}.json"
    if not path.exists():
        available = [p.stem for p in QUERIES_DIR.glob("*.json") if not p.name.startswith("_")]
        raise FileNotFoundError(
            f"Query profile '{slug}' not found.\n"
            f"Available: {', '.join(available) or '(none)'}\n"
            f"Create one from queries/_template.json"
        )
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    return QueryProfile.from_dict(data, path=path)


def save_query(profile: QueryProfile) -> Path:
    QUERIES_DIR.mkdir(parents=True, exist_ok=True)
    path = QUERIES_DIR / f"{profile.slug}.json"
    payload = {
        "name": profile.name,
        "slug": profile.slug,
        "title": profile.title,
        "description": profile.description,
        "account_label": profile.account_label,
        "jql": profile.jql,
        "jira_url": profile.jira_url,
        "include_comments": profile.include_comments,
    }
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    return path
