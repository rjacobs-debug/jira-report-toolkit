"""Export Jira issues to CSV/JSON via the REST API."""

from __future__ import annotations

import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from jira_report.ticket_product import PRODUCT_FIELD_ID, custom_field_value

PAGE_SIZE = 100
COMMENT_PAGE_SIZE = 100

FIELDS = [
    "summary",
    "description",
    "issuetype",
    "status",
    "priority",
    "resolution",
    "assignee",
    "reporter",
    "created",
    "updated",
    "resolutiondate",
    "labels",
    "components",
    "fixVersions",
    "versions",
    "project",
    PRODUCT_FIELD_ID,
]


def get_token() -> str:
    token = os.environ.get("JIRA_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "Missing JIRA_TOKEN.\n\n"
            "Set your PAT first:\n"
            "  export JIRA_TOKEN='paste-your-pat-here'\n"
        )
    return token


def validate_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url.startswith("https://"):
        raise ValueError("JIRA_URL must start with https://")
    return url


def jira_get(url: str, token: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    response = requests.get(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        },
        params=params,
        timeout=120,
    )
    if response.status_code == 401:
        raise RuntimeError("Error 401: Invalid or expired PAT.")
    if response.status_code == 403:
        raise RuntimeError("Error 403: PAT works, but API access is denied.")
    if response.status_code >= 400:
        body = (response.text or "").strip()
        if len(body) > 500:
            body = body[:500] + "..."
        raise RuntimeError(
            f"Error {response.status_code} from Jira:\n"
            f"  URL: {response.url}\n"
            f"  Response: {body or '(empty body)'}"
        )
    return response.json()


def verify_connection(base_url: str, token: str) -> str:
    user = jira_get(f"{base_url.rstrip('/')}/rest/api/2/myself", token)
    return user.get("displayName") or user.get("name") or "unknown"


def fetch_all_issues(base_url: str, token: str, jql: str) -> list[dict[str, Any]]:
    search_url = f"{base_url.rstrip('/')}/rest/api/2/search"
    issues: list[dict[str, Any]] = []
    start_at = 0

    while True:
        data = jira_get(
            search_url,
            token,
            params={
                "jql": jql,
                "startAt": start_at,
                "maxResults": PAGE_SIZE,
                "fields": ",".join(FIELDS),
            },
        )
        batch = data.get("issues", [])
        issues.extend(batch)
        total = data.get("total", 0)
        print(f"Fetched {len(issues)} / {total}")

        if start_at + PAGE_SIZE >= total:
            break
        start_at += PAGE_SIZE

    return issues


def comment_body_text(body: Any) -> str:
    if body is None:
        return ""
    if isinstance(body, str):
        return body.strip()
    return json.dumps(body, ensure_ascii=False)


def format_comments(comments: list[dict[str, Any]]) -> str:
    blocks: list[str] = []
    for comment in comments:
        created = comment.get("created") or ""
        author = person_name(comment.get("author"))
        body = comment_body_text(comment.get("body"))
        blocks.append(f"[{created}] {author}:\n{body}")
    return "\n\n---\n\n".join(blocks)


def fetch_issue_comments(base_url: str, token: str, issue_key: str) -> list[dict[str, Any]]:
    comment_url = f"{base_url.rstrip('/')}/rest/api/2/issue/{issue_key}/comment"
    comments: list[dict[str, Any]] = []
    start_at = 0

    while True:
        data = jira_get(
            comment_url,
            token,
            params={"startAt": start_at, "maxResults": COMMENT_PAGE_SIZE},
        )
        batch = data.get("comments", [])
        comments.extend(batch)
        total = data.get("total", len(comments))

        if start_at + COMMENT_PAGE_SIZE >= total or not batch:
            break
        start_at += COMMENT_PAGE_SIZE

    return comments


def attach_comments(base_url: str, token: str, issues: list[dict[str, Any]]) -> None:
    total = len(issues)
    if total == 0:
        return

    print(f"Fetching comments for {total} issues...")
    for index, issue in enumerate(issues, start=1):
        issue_key = issue.get("key", "")
        issue["_comments"] = fetch_issue_comments(base_url, token, issue_key)
        if index % 25 == 0 or index == total:
            print(f"  Comments: {index} / {total}")


def name_list(items: list[dict[str, Any]] | None) -> str:
    if not items:
        return ""
    return ", ".join(item.get("name", "") for item in items if item.get("name"))


def person_name(person: dict[str, Any] | None) -> str:
    if not person:
        return ""
    return person.get("displayName") or person.get("name") or ""


def flatten_issue(issue: dict[str, Any]) -> dict[str, str]:
    fields = issue.get("fields") or {}
    comments = issue.get("_comments") or []
    return {
        "key": issue.get("key", ""),
        "summary": fields.get("summary") or "",
        "description": fields.get("description") or "",
        "issue_type": (fields.get("issuetype") or {}).get("name", ""),
        "status": (fields.get("status") or {}).get("name", ""),
        "priority": (fields.get("priority") or {}).get("name", ""),
        "resolution": (fields.get("resolution") or {}).get("name", ""),
        "assignee": person_name(fields.get("assignee")),
        "reporter": person_name(fields.get("reporter")),
        "created": fields.get("created") or "",
        "updated": fields.get("updated") or "",
        "resolved": fields.get("resolutiondate") or "",
        "labels": ", ".join(fields.get("labels") or []),
        "components": name_list(fields.get("components")),
        "fix_versions": name_list(fields.get("fixVersions")),
        "affected_versions": name_list(fields.get("versions")),
        "project": (fields.get("project") or {}).get("key", ""),
        "product": custom_field_value(fields.get(PRODUCT_FIELD_ID)),
        "comment_count": str(len(comments)),
        "comments": format_comments(comments),
    }


def issue_csv_fieldnames() -> list[str]:
    return list(flatten_issue({"key": "", "fields": {}}).keys())


def write_csv(rows: list[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys()) if rows else issue_csv_fieldnames()

    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_json(
    rows: list[dict[str, str]],
    path: Path,
    *,
    jql: str,
    query_name: str = "",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "query_name": query_name,
        "jql": jql,
        "issue_count": len(rows),
        "issues": rows,
    }
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)


def export_issues(
    *,
    jql: str,
    output_dir: Path,
    jira_url: str,
    include_comments: bool = True,
    query_name: str = "",
) -> tuple[Path, Path, list[dict[str, str]]]:
    """Export issues to output_dir/issues.csv and issues.json. Returns paths and rows."""
    token = get_token()
    base_url = validate_url(jira_url)

    display_name = verify_connection(base_url, token)
    print(f"Connected as: {display_name}")
    print(f"JQL: {jql}")

    issues = fetch_all_issues(base_url, token, jql)
    if include_comments:
        attach_comments(base_url, token, issues)

    rows = [flatten_issue(issue) for issue in issues]
    csv_path = output_dir / "issues.csv"
    json_path = output_dir / "issues.json"

    write_csv(rows, csv_path)
    write_json(rows, json_path, jql=jql, query_name=query_name)

    if rows:
        print(f"Wrote {len(rows)} issues to {output_dir}/")
    else:
        print(f"No issues matched your JQL — wrote empty export files to {output_dir}/")
    return csv_path, json_path, rows
