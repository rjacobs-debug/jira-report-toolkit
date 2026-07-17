#!/usr/bin/env python3
"""Download a stratified sample of Jira .log attachments and extract error patterns."""

from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import requests

TOOLKIT = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLKIT))

from jira_report.export import get_token, jira_get, validate_url  # noqa: E402

REPORT_DIR = TOOLKIT / "outputs" / "leadership-07-07-25-07-07-26"
TICKETS_CSV = REPORT_DIR / "tickets-with-log-files.csv"
OUT_DIR = REPORT_DIR / "log-analysis"
LOG_DIR = OUT_DIR / "downloaded-logs"
SAMPLE_PER_THEME = 8
MAX_TICKETS = 120

# High-signal error patterns. HCAP onFailure stubs in command JSON are excluded.
ERROR_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("Patient discharged visit / PX 400", re.compile(
        r"discharged visit is assigned|CurriculumFactory.*ERROR:\s*400|getChannelLineup\(\): ERROR", re.I)),
    ("PLS auth / 401 unauthorized", re.compile(
        r"getRestTest\(\): status: 401|isPLSRequestUnauthorized\s*=\s*true|401 Unauthorized", re.I)),
    ("PLS WAMP session error", re.compile(
        r"checkStatusWAMP\(\): ERROR:\s*403|session not open", re.I)),
    ("WAMP / websocket disconnect", re.compile(
        r"no WAMP connection|WAMP Disconnect: lost|wamp.*disconnect", re.I)),
    ("HCAP command failure (actual)", re.compile(
        r"HCAP failure|FAILURE:\s*hcap|HCAP_.*FAILURE|\"result\"\s*:\s*false", re.I)),
    ("ScreenSaver content failure", re.compile(
        r"ScreenSaverFactory.*getRemoteContent\(\): ERROR", re.I)),
    ("TVGuide timezone mismatch", re.compile(
        r"TVGuide:.*getTimezoneDifferenceMinutes\(\): ERROR", re.I)),
    ("UI formatDate TypeError", re.compile(
        r"formatDate.*Cannot read property .replace. of undefined", re.I)),
    ("FocusService / JS TypeError", re.compile(
        r"FocusService.*TypeError|querySelectorAll.*undefined", re.I)),
    ("Script load failure", re.compile(
        r"ScriptLoader\(\):.*FAILED:\s*[1-9]|UNRESOLVED:\s*[1-9]", re.I)),
    ("Network / connection refused", re.compile(
        r"connection refused|ECONNREFUSED|connect\(\) failed", re.I)),
    ("Upstream / nginx proxy error", re.compile(
        r"connect\(\) failed.*upstream|upstream.*failed|404 Not Found.*nginx", re.I)),
    ("TV power / standby / warm mode", re.compile(
        r"warm mode|standby|power_mode_changed", re.I)),
    ("Channel / tuner / HDMI", re.compile(
        r"getChannelLineup\(\): ERROR|HCAP_CHANNEL_CHANGE_RESULT_UNKNOWN_FAILURE|HDMI", re.I)),
    ("Exception / stack trace", re.compile(r"Exception|Traceback|java\.lang\.", re.I)),
    ("Generic ERROR level", re.compile(r"\[error\]", re.I)),
]


def load_env() -> tuple[str, str]:
    env_path = TOOLKIT / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            os.environ.setdefault(key.strip(), val.strip().strip("'\""))
    base = validate_url(os.environ.get("JIRA_URL", "https://service.getwellnetwork.com"))
    return base, get_token()


def stratified_sample(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    by_theme: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        by_theme[row.get("theme") or "Unknown"].append(row)
    picked: list[dict[str, str]] = []
    seen: set[str] = set()
    for theme in sorted(by_theme, key=lambda t: -len(by_theme[t])):
        for row in by_theme[theme][:SAMPLE_PER_THEME]:
            if row["key"] not in seen:
                picked.append(row)
                seen.add(row["key"])
    for row in rows:
        if len(picked) >= MAX_TICKETS:
            break
        if row["key"] not in seen:
            picked.append(row)
            seen.add(row["key"])
    return picked[:MAX_TICKETS]


def fetch_issue_attachments(base: str, token: str, issue_key: str) -> list[dict[str, Any]]:
    data = jira_get(
        f"{base}/rest/api/2/issue/{issue_key}",
        token,
        params={"fields": "attachment"},
    )
    return data.get("fields", {}).get("attachment") or []


def download_log(base: str, token: str, attachment: dict[str, Any], dest: Path) -> bool:
    url = attachment.get("content")
    filename = attachment.get("filename", "")
    if not url or not filename.lower().endswith(".log"):
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return True
    resp = requests.get(
        url,
        headers={"Authorization": f"Bearer {token}", "Accept": "*/*"},
        timeout=120,
    )
    if resp.status_code >= 400:
        return False
    dest.write_bytes(resp.content)
    return True


def normalize_line(line: str) -> str:
    line = line.strip()
    if len(line) > 240:
        line = line[:240] + "..."
    return line


def categorize_log(text: str) -> tuple[Counter[str], Counter[str]]:
    categories: Counter[str] = Counter()
    examples: Counter[str] = Counter()
    for line in text.splitlines():
        if not line.strip():
            continue
        matched = False
        for label, pattern in ERROR_RULES:
            if pattern.search(line):
                categories[label] += 1
                examples.setdefault(label, normalize_line(line))
                matched = True
                break
        if not matched and re.search(r"\berror\b|\bfail", line, re.I):
            categories["Other error/fail mention"] += 1
    return categories, examples


def main() -> int:
    if not TICKETS_CSV.exists():
        print(f"Missing {TICKETS_CSV}", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    with TICKETS_CSV.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    sample = stratified_sample(rows)
    base, token = load_env()

    aggregate_cats: Counter[str] = Counter()
    aggregate_examples: dict[str, str] = {}
    ticket_results: list[dict[str, Any]] = []
    download_stats = {"attempted": 0, "downloaded": 0, "missing": 0, "errors": 0}

    for i, row in enumerate(sample, 1):
        key = row["key"]
        expected_logs = [x.strip() for x in (row.get("log_files") or "").split(";") if x.strip()]
        issue_result: dict[str, Any] = {
            "key": key,
            "summary": row.get("summary"),
            "theme": row.get("theme"),
            "expected_logs": expected_logs,
            "downloaded_logs": [],
            "categories": {},
            "top_category": None,
        }
        try:
            attachments = fetch_issue_attachments(base, token, key)
            log_attachments = [a for a in attachments if str(a.get("filename", "")).lower().endswith(".log")]
            if not log_attachments and expected_logs:
                download_stats["missing"] += 1
            for att in log_attachments:
                download_stats["attempted"] += 1
                fname = att["filename"]
                dest = LOG_DIR / key / fname
                ok = download_log(base, token, att, dest)
                if not ok:
                    download_stats["errors"] += 1
                    continue
                download_stats["downloaded"] += 1
                text = dest.read_text(encoding="utf-8", errors="replace")
                cats, examples = categorize_log(text)
                issue_result["downloaded_logs"].append(fname)
                for label, count in cats.items():
                    issue_result["categories"][label] = issue_result["categories"].get(label, 0) + count
                    aggregate_cats[label] += count
                    if label not in aggregate_examples and label in examples:
                        aggregate_examples[label] = examples[label]
        except Exception as exc:  # noqa: BLE001
            issue_result["error"] = str(exc)
            download_stats["errors"] += 1

        if issue_result["categories"]:
            issue_result["top_category"] = max(issue_result["categories"], key=issue_result["categories"].get)
        ticket_results.append(issue_result)
        if i % 10 == 0:
            print(f"Processed {i}/{len(sample)} tickets...", flush=True)
        time.sleep(0.15)

    ranked = aggregate_cats.most_common()
    summary = {
        "sample_size": len(sample),
        "download_stats": download_stats,
        "aggregate_error_categories": [
            {
                "category": cat,
                "count": count,
                "example": aggregate_examples.get(cat),
                "tickets_with_category": sum(
                    1 for t in ticket_results if cat in t.get("categories", {})
                ),
            }
            for cat, count in ranked
        ],
        "tickets": ticket_results,
    }

    out_json = OUT_DIR / "log-error-analysis.json"
    out_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Markdown summary
    lines = [
        "# Log Error Analysis (Sample)",
        "",
        f"- Tickets sampled: **{len(sample)}**",
        f"- Logs downloaded: **{download_stats['downloaded']}**",
        f"- Source CSV: `{TICKETS_CSV.name}`",
        "",
        "## Most common error categories",
        "",
        "| Category | Line hits | Tickets | Example |",
        "|---|---:|---:|---|",
    ]
    for item in summary["aggregate_error_categories"][:20]:
        ex = (item.get("example") or "").replace("|", "\\|")
        lines.append(
            f"| {item['category']} | {item['count']} | {item['tickets_with_category']} | {ex} |"
        )
    (OUT_DIR / "log-error-analysis.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "out": str(out_json), "download_stats": download_stats}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
