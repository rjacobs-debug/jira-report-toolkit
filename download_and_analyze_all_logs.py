#!/usr/bin/env python3
"""Download all Jira .log attachments and analyze patterns by reported issue theme."""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

TOOLKIT = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLKIT))

from jira_report.export import get_token, jira_get, validate_url  # noqa: E402

REPORT_DIR = TOOLKIT / "outputs" / "leadership-07-07-25-07-07-26"
TICKETS_CSV = REPORT_DIR / "tickets-with-log-files.csv"
OUT_DIR = REPORT_DIR / "log-analysis"
LOG_DIR = OUT_DIR / "all-downloaded-logs"
CHECKPOINT = OUT_DIR / "full-download-checkpoint.json"

ERROR_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "Patient discharged visit / PX 400",
        "HL7 discharge left visit on room; PX APIs return 400. Blocks guide, education, apps.",
        re.compile(
            r"discharged visit is assigned|CurriculumFactory.*ERROR:\s*400|getChannelLineup\(\): ERROR",
            re.I,
        ),
    ),
    (
        "PLS auth / 401 unauthorized",
        "TV cannot authenticate with GetWell Platform at boot.",
        re.compile(
            r"getRestTest\(\): status: 401|isPLSRequestUnauthorized\s*=\s*true|401 Unauthorized",
            re.I,
        ),
    ),
    (
        "PLS WAMP session error",
        "WAMP session unauthorized or not open.",
        re.compile(r"checkStatusWAMP\(\): ERROR:\s*403|session not open", re.I),
    ),
    (
        "WAMP / websocket disconnect",
        "Real-time control channel lost; affects remote/mobile control.",
        re.compile(r"no WAMP connection|WAMP Disconnect: lost|wamp.*disconnect", re.I),
    ),
    (
        "HCAP command failure (actual)",
        "LG middleware rejected a hardware command.",
        re.compile(r"HCAP failure|FAILURE:\s*hcap|HCAP_.*FAILURE|\"result\"\s*:\s*false", re.I),
    ),
    (
        "ScreenSaver content failure",
        "Remote screen saver content fetch failed (ERROR -1).",
        re.compile(r"ScreenSaverFactory.*getRemoteContent\(\): ERROR", re.I),
    ),
    (
        "TVGuide timezone mismatch",
        "Location timezone config mismatch breaks channel guide.",
        re.compile(r"TVGuide:.*getTimezoneDifferenceMinutes\(\): ERROR", re.I),
    ),
    (
        "UI formatDate TypeError",
        "Missing date field causes blank homescreen.",
        re.compile(r"formatDate.*Cannot read property .replace. of undefined", re.I),
    ),
    (
        "FocusService / JS TypeError",
        "DOM focus layer broken; UI may appear frozen.",
        re.compile(r"FocusService.*TypeError|querySelectorAll.*undefined", re.I),
    ),
    (
        "Script load failure",
        "GetWell JS bundle failed to load on TV.",
        re.compile(r"ScriptLoader\(\):.*FAILED:\s*[1-9]|UNRESOLVED:\s*[1-9]", re.I),
    ),
    (
        "Network / connection refused",
        "TCP connection refused to backend service.",
        re.compile(r"connection refused|ECONNREFUSED|connect\(\) failed", re.I),
    ),
    (
        "Upstream / nginx proxy error",
        "Nginx/upstream returned error or 404.",
        re.compile(r"connect\(\) failed.*upstream|upstream.*failed|404 Not Found.*nginx", re.I),
    ),
    (
        "TV power / standby / warm mode",
        "TV in warm/standby power state.",
        re.compile(r"warm mode|standby|power_mode_changed", re.I),
    ),
    (
        "Channel / tuner / HDMI",
        "Channel lineup, tuner, or HDMI path issue.",
        re.compile(
            r"getChannelLineup\(\): ERROR|HCAP_CHANNEL_CHANGE_RESULT_UNKNOWN_FAILURE|HDMI",
            re.I,
        ),
    ),
    (
        "Exception / stack trace",
        "Unhandled exception in application.",
        re.compile(r"Exception|Traceback|java\.lang\.", re.I),
    ),
]

# Expected dominant log patterns per reported theme (for correlation scoring)
THEME_EXPECTED: dict[str, list[str]] = {
    "TV No Signal / Black Screen": [
        "Channel / tuner / HDMI",
        "ScreenSaver content failure",
        "Patient discharged visit / PX 400",
        "HCAP command failure (actual)",
    ],
    "TV Frozen / Stuck": [
        "ScreenSaver content failure",
        "FocusService / JS TypeError",
        "WAMP / websocket disconnect",
        "UI formatDate TypeError",
    ],
    "TV Power / Won't Turn On": [
        "TV power / standby / warm mode",
        "ScreenSaver content failure",
        "HCAP command failure (actual)",
    ],
    "TV Channels / Guide Issues": [
        "TVGuide timezone mismatch",
        "Patient discharged visit / PX 400",
        "Channel / tuner / HDMI",
    ],
    "TV Audio / No Sound": [
        "HCAP command failure (actual)",
        "Channel / tuner / HDMI",
    ],
    "Pillow Speaker / Call Bell": [
        "WAMP / websocket disconnect",
        "HCAP command failure (actual)",
    ],
    "Login / Access Failure": [
        "PLS auth / 401 unauthorized",
        "UI formatDate TypeError",
        "Patient discharged visit / PX 400",
    ],
    "TV Down / Offline": [
        "Network / connection refused",
        "WAMP / websocket disconnect",
        "PLS auth / 401 unauthorized",
    ],
    "Configuration / Setup": [
        "PLS auth / 401 unauthorized",
        "Patient discharged visit / PX 400",
    ],
    "Patient Education / Content": [
        "Patient discharged visit / PX 400",
        "ScreenSaver content failure",
    ],
}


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


def load_checkpoint() -> dict[str, Any]:
    if CHECKPOINT.exists():
        return json.loads(CHECKPOINT.read_text())
    return {"completed_keys": [], "stats": {}}


def save_checkpoint(data: dict[str, Any]) -> None:
    CHECKPOINT.write_text(json.dumps(data, indent=2), encoding="utf-8")


def fetch_attachments(base: str, token: str, issue_key: str) -> list[dict[str, Any]]:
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


def analyze_log_text(text: str) -> dict[str, Any]:
    categories: Counter[str] = Counter()
    examples: dict[str, str] = {}
    error_lines: Counter[str] = Counter()

    for line in text.splitlines():
        if not line.strip():
            continue
        for label, _, pattern in ERROR_RULES:
            if pattern.search(line):
                categories[label] += 1
                if label not in examples:
                    examples[label] = line.strip()[:200]
                break
        if "[error]" in line.lower():
            msg = re.sub(r"^\d{4}-\d{2}-\d{2}[^]]*\]\s*", "", line)
            msg = re.sub(r"^\[[^\]]+\]\s*", "", msg).strip()
            if "discharged visit" in msg:
                bucket = "Discharged visit on location"
            elif "WAMP" in msg:
                bucket = "WAMP connection failure"
            elif "ScreenSaver" in msg:
                bucket = "ScreenSaver content failure"
            elif "TVGuide" in msg:
                bucket = "TVGuide error"
            elif "FocusService" in msg:
                bucket = "FocusService error"
            elif "formatDate" in msg:
                bucket = "formatDate TypeError"
            else:
                bucket = msg[:80] + ("..." if len(msg) > 80 else "")
            error_lines[bucket] += 1

    top_cat = categories.most_common(1)[0][0] if categories else None
    return {
        "categories": dict(categories),
        "top_category": top_cat,
        "examples": examples,
        "top_error_lines": error_lines.most_common(5),
        "has_actionable_error": bool(categories),
    }


def analyze_local_logs(ticket_meta: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for key_dir in sorted(LOG_DIR.iterdir()):
        if not key_dir.is_dir():
            continue
        key = key_dir.name
        meta = ticket_meta.get(key, {})
        combined_cats: Counter[str] = Counter()
        all_examples: dict[str, str] = {}
        log_files: list[str] = []
        all_error_lines: Counter[str] = Counter()

        for log_path in sorted(key_dir.glob("*.log")):
            text = log_path.read_text(encoding="utf-8", errors="replace")
            analysis = analyze_log_text(text)
            log_files.append(log_path.name)
            for cat, cnt in analysis["categories"].items():
                combined_cats[cat] += cnt
            all_examples.update(analysis["examples"])
            for msg, cnt in analysis["top_error_lines"]:
                all_error_lines[msg] += cnt

        if not log_files:
            continue

        top_cat = combined_cats.most_common(1)[0][0] if combined_cats else None
        theme = meta.get("theme", "Unknown")
        expected = THEME_EXPECTED.get(theme, [])
        matched_expected = [e for e in expected if e in combined_cats]
        correlation = (
            "Strong"
            if matched_expected and combined_cats.most_common(1)[0][0] in expected
            else ("Partial" if matched_expected else "Weak")
        )

        results.append(
            {
                "key": key,
                "summary": meta.get("summary", ""),
                "theme": theme,
                "log_files": log_files,
                "categories": dict(combined_cats),
                "top_category": top_cat,
                "top_error_lines": all_error_lines.most_common(5),
                "expected_patterns": expected,
                "matched_expected": matched_expected,
                "correlation": correlation,
                "examples": {k: all_examples[k] for k in list(combined_cats.keys())[:3]},
            }
        )
    return results


def build_theme_analysis(ticket_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_theme: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in ticket_results:
        by_theme[t["theme"]].append(t)

    theme_reports: list[dict[str, Any]] = []
    for theme, tickets in sorted(by_theme.items(), key=lambda x: -len(x[1])):
        n = len(tickets)
        pattern_counts: Counter[str] = Counter()
        correlation_counts = Counter(t["correlation"] for t in tickets)
        for t in tickets:
            for cat in t["categories"]:
                pattern_counts[cat] += 1

        top_patterns = []
        for cat, ticket_hits in pattern_counts.most_common(8):
            root = next((rc for lbl, rc, _ in ERROR_RULES if lbl == cat), "")
            pct = round(100 * ticket_hits / n, 1)
            example_keys = [t["key"] for t in tickets if cat in t["categories"]][:8]
            top_patterns.append(
                {
                    "pattern": cat,
                    "tickets_with_pattern": ticket_hits,
                    "pct_of_theme": pct,
                    "suspected_root_cause": root,
                    "example_tickets": example_keys,
                }
            )

        expected = THEME_EXPECTED.get(theme, [])
        dominant = top_patterns[0] if top_patterns else None
        aligns = dominant and dominant["pattern"] in expected

        theme_reports.append(
            {
                "theme": theme,
                "ticket_count": n,
                "correlation_strong": correlation_counts.get("Strong", 0),
                "correlation_partial": correlation_counts.get("Partial", 0),
                "correlation_weak": correlation_counts.get("Weak", 0),
                "dominant_log_pattern": dominant["pattern"] if dominant else None,
                "dominant_pct": dominant["pct_of_theme"] if dominant else 0,
                "aligns_with_reported_issue": aligns,
                "top_patterns": top_patterns,
                "all_ticket_keys": [t["key"] for t in tickets],
            }
        )
    return theme_reports


def write_reports(
    ticket_results: list[dict[str, Any]],
    theme_reports: list[dict[str, Any]],
    download_stats: dict[str, int],
) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "download_stats": download_stats,
        "tickets_analyzed": len(ticket_results),
        "theme_analysis": theme_reports,
        "tickets": ticket_results,
    }
    (OUT_DIR / "full-log-analysis-by-issue.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )

    # Markdown report
    L: list[str] = [
        "# Full Log Analysis by Reported Issue",
        "",
        f"**Generated:** {datetime.now().strftime('%B %d, %Y')}  ",
        f"**Tickets with downloaded logs:** {len(ticket_results):,}  ",
        f"**Download stats:** {json.dumps(download_stats)}",
        "",
        "---",
        "",
        "## Executive summary",
        "",
        "This report correlates **SmartTV device log error patterns** with the **issue theme reported** on each ticket. "
        "For each symptom category (black screen, frozen, power, etc.), it shows which log signatures appear most often "
        "and whether those signatures explain the reported problem.",
        "",
        "### Key finding: does the log match the reported issue?",
        "",
        "| Reported issue theme | Tickets | Dominant log pattern | % with pattern | Log matches issue? |",
        "|---|---:|---|---:|---|",
    ]
    for tr in theme_reports[:15]:
        align = "Yes" if tr["aligns_with_reported_issue"] else "Partial"
        dom = tr["dominant_log_pattern"] or "—"
        L.append(
            f'| {tr["theme"]} | {tr["ticket_count"]} | {dom} | {tr["dominant_pct"]}% | {align} |'
        )

    L += ["", "---", "", "## Detailed analysis by reported issue", ""]

    for tr in theme_reports:
        L += [
            f'### {tr["theme"]} ({tr["ticket_count"]} tickets)',
            "",
            f"**Log-issue correlation:** Strong={tr['correlation_strong']}, "
            f"Partial={tr['correlation_partial']}, Weak={tr['correlation_weak']}",
            "",
            "| Log pattern | Tickets | % of theme | Suspected root cause | Example tickets |",
            "|---|---:|---:|---|---|",
        ]
        for p in tr["top_patterns"][:6]:
            rc = (p["suspected_root_cause"] or "")[:70]
            ex = ", ".join(p["example_tickets"][:5])
            L.append(
                f'| {p["pattern"]} | {p["tickets_with_pattern"]} | {p["pct_of_theme"]}% | {rc} | {ex} |'
            )
        L += ["", "**All ticket numbers:**", ""]
        keys = tr["all_ticket_keys"]
        for i in range(0, len(keys), 8):
            L.append(", ".join(keys[i : i + 8]))
        L += ["", "---", ""]

    (OUT_DIR / "full-log-analysis-by-issue.md").write_text("\n".join(L), encoding="utf-8")

    # CSV: ticket-level
    with (OUT_DIR / "full-log-analysis-tickets.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "key",
                "theme",
                "summary",
                "top_log_pattern",
                "correlation",
                "matched_expected",
                "log_files",
            ],
        )
        w.writeheader()
        for t in ticket_results:
            w.writerow(
                {
                    "key": t["key"],
                    "theme": t["theme"],
                    "summary": (t.get("summary") or "").strip(),
                    "top_log_pattern": t.get("top_category") or "",
                    "correlation": t.get("correlation") or "",
                    "matched_expected": "; ".join(t.get("matched_expected") or []),
                    "log_files": "; ".join(t.get("log_files") or []),
                }
            )

    # CSV: theme-pattern matrix
    with (OUT_DIR / "full-log-analysis-theme-patterns.csv").open(
        "w", newline="", encoding="utf-8"
    ) as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "theme",
                "pattern",
                "tickets_with_pattern",
                "pct_of_theme",
                "suspected_root_cause",
                "example_tickets",
            ],
        )
        w.writeheader()
        for tr in theme_reports:
            for p in tr["top_patterns"]:
                w.writerow(
                    {
                        "theme": tr["theme"],
                        "pattern": p["pattern"],
                        "tickets_with_pattern": p["tickets_with_pattern"],
                        "pct_of_theme": p["pct_of_theme"],
                        "suspected_root_cause": p["suspected_root_cause"],
                        "example_tickets": ", ".join(p["example_tickets"]),
                    }
                )


def download_all(rows: list[dict[str, str]], base: str, token: str, delay: float) -> dict[str, int]:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    cp = load_checkpoint()
    completed = set(cp.get("completed_keys") or [])
    stats = Counter(cp.get("stats") or {})
    stats.update({"attempted": 0, "downloaded": 0, "skipped_existing": 0, "no_logs": 0, "errors": 0})

    total = len(rows)
    for i, row in enumerate(rows, 1):
        key = row["key"]
        if key in completed:
            continue
        try:
            attachments = fetch_attachments(base, token, key)
            log_atts = [a for a in attachments if str(a.get("filename", "")).lower().endswith(".log")]
            if not log_atts:
                stats["no_logs"] += 1
                completed.add(key)
                cp["completed_keys"] = sorted(completed)
                cp["stats"] = dict(stats)
                if i % 25 == 0:
                    save_checkpoint(cp)
                continue
            got_any = False
            for att in log_atts:
                stats["attempted"] += 1
                dest = LOG_DIR / key / att["filename"]
                if dest.exists() and dest.stat().st_size > 0:
                    stats["skipped_existing"] += 1
                    got_any = True
                    continue
                if download_log(base, token, att, dest):
                    stats["downloaded"] += 1
                    got_any = True
                else:
                    stats["errors"] += 1
            if not got_any and log_atts:
                stats["errors"] += 1
        except Exception:
            stats["errors"] += 1

        completed.add(key)
        cp["completed_keys"] = sorted(completed)
        cp["stats"] = dict(stats)
        if i % 25 == 0:
            save_checkpoint(cp)
            print(
                f"[{i}/{total}] downloaded={stats['downloaded']} "
                f"skipped={stats['skipped_existing']} errors={stats['errors']}",
                flush=True,
            )
        time.sleep(delay)

    save_checkpoint(cp)
    return dict(stats)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-only", action="store_true")
    parser.add_argument("--analyze-only", action="store_true")
    parser.add_argument("--delay", type=float, default=0.12, help="Seconds between Jira API calls")
    args = parser.parse_args()

    if not TICKETS_CSV.exists():
        print(f"Missing {TICKETS_CSV}", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with TICKETS_CSV.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    ticket_meta = {r["key"]: r for r in rows}

    download_stats: dict[str, int] = {}
    if not args.analyze_only:
        base, token = load_env()
        print(f"Downloading logs for {len(rows)} tickets...", flush=True)
        download_stats = download_all(rows, base, token, args.delay)
        print("Download complete:", download_stats, flush=True)
        if args.download_only:
            return 0

    print("Analyzing downloaded logs...", flush=True)
    ticket_results = analyze_local_logs(ticket_meta)
    theme_reports = build_theme_analysis(ticket_results)
    if not download_stats:
        download_stats = load_checkpoint().get("stats", {})
    write_reports(ticket_results, theme_reports, download_stats)
    print(
        json.dumps(
            {
                "ok": True,
                "tickets_analyzed": len(ticket_results),
                "themes": len(theme_reports),
                "outputs": [
                    str(OUT_DIR / "full-log-analysis-by-issue.md"),
                    str(OUT_DIR / "full-log-analysis-by-issue.json"),
                ],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
