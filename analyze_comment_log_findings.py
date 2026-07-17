#!/usr/bin/env python3
"""Mine Jira ticket comments for support-documented log findings."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

TOOLKIT = Path(__file__).resolve().parent
REPORT_DIR = TOOLKIT / "outputs" / "leadership-07-07-25-07-07-26"
TICKETS_CSV = REPORT_DIR / "tickets-with-log-files.csv"
SOURCES_DIR = REPORT_DIR / "sources"
OUT_DIR = REPORT_DIR / "log-analysis"

# Log-specific signatures (avoid matching customer symptom narratives)
LOG_SIGNATURE = re.compile(
    r"status:\s*401|401 Unauthorized|isDeviceRegistered|isPLSRequestUnauthorized"
    r"|HCAP_RESULT|HCAP.*fail|onFailure|command_id\s*="
    r"|connect\(\) failed|connection refused|ECONNREFUSED|host not found in upstream"
    r"|nginx.*(?:error|fail|emerg)|upstream.*failed"
    r"|no WAMP connection|websocket.*(?:close|error|disconnect)"
    r"|warm mode|standby mode|power state"
    r"|FocusService.*TypeError|querySelectorAll.*undefined"
    r"|FAILED:\s*[1-9]|loadScript.*fail"
    r"|Exception|Traceback|at com\.gwn\.|java\.lang\."
    r"|\[error\]|\[ERROR\]| level=ERROR "
    r"|\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}.*\[(?:log|error|warn)\]"
    r"|cpuVersion|hcapVersion|ptcVersion|sendSystemInfo"
    r"|getwell_hoi_adt|Can't connect to \d+\.\d+\.\d+\.\d+:\d+"
    r"|audio mode \d+|mute_on_tv_input|MobileRemote:"
    r"|TVGuide:|channel_changed|errorMessage.*HCAP"
    r"|RDC commands.*(?:Reboot|Restart|Sanitize)"
    r"|reboot loop|restart loop",
    re.I,
)

LOG_ANALYSIS_PHRASES = re.compile(
    r"logs?\s+(?:show|indicate|confirm|prove|review|reveal|suggest|found|contain|display)"
    r"|from the logs?"
    r"|in the logs?"
    r"|reviewing (?:the )?logs?"
    r"|log review"
    r"|HCAP failure found"
    r"|root cause.*(?:log|HCAP|nginx|connection|firmware|network|ethernet|cable)"
    r"|most likely.*(?:log|HCAP|firmware|nginx|connection|ethernet|cable|WAMP|registration)"
    r"|(?:appears|seems) (?:to be|that).*(?:from|in) (?:the )?logs?"
    r"|what the logs prove"
    r"|based on (?:these |the )?logs"
    r"|did not appear in the logs"
    r"|pasted (?:from )?(?:the )?logs",
    re.I,
)

ATTACHMENT_ONLY = re.compile(r"^\s*(\[\^[^\]]+\.log\]\s*)+$", re.I)
LOG_ATTACHMENT_REF = re.compile(r"\[\^[^\]]+\.log\]", re.I)
CODE_BLOCK = re.compile(r"\{code(?::\w+)?\}([\s\S]*?)\{code\}", re.I)

GENERIC_COLLECTION = re.compile(
    r"(?:downloaded|grabbed|pulled|gathered|attached) (?:the )?logs?"
    r"|went to the ST (?:to )?(?:grab|pull|gather|download)"
    r"|logged into (?:ST|MC).*?(?:downloaded|grabbed|pulled|gathered)",
    re.I,
)

CATEGORY_RULES: list[dict[str, Any]] = [
    {
        "category": "PLS auth / 401 unauthorized",
        "root_cause": "Device registration or PLS token expired; re-provision or re-register device",
        "patterns": [
            re.compile(r"status:\s*401|401 Unauthorized|isPLSRequestUnauthorized\s*=\s*true", re.I),
            re.compile(r"isDeviceRegistered\s*=\s*false|device not registered|reprovision|re-register", re.I),
        ],
    },
    {
        "category": "HCAP / middleware command failure",
        "root_cause": "LG HCAP layer rejecting tune/power/volume commands; firmware, coax, or hardware interface issue",
        "patterns": [
            re.compile(r"HCAP.*fail|HCAP_RESULT_FAILURE|hcap.*fail|onFailure|command.*failed|HCAP failure", re.I),
            re.compile(r"channel_changed.*errorMessage|video never lock", re.I),
        ],
    },
    {
        "category": "Network / connection refused",
        "root_cause": "Ethernet/WiFi drop, bad cable, switch port, or IP reassignment",
        "patterns": [
            re.compile(r"connection refused|ECONNREFUSED|connect\(\) failed|can't connect to \d+\.\d+", re.I),
            re.compile(r"lost connection|ethernet cable|no IP assigned|all packets lost", re.I),
        ],
    },
    {
        "category": "Upstream / nginx proxy error",
        "root_cause": "VLS nginx failed at startup (often DNS/upstream); manual nginx restart required",
        "patterns": [
            re.compile(r"nginx.*(?:error|fail|emerg)|host not found in upstream|upstream.*failed", re.I),
            re.compile(r"HTTP_Streaming|restart nginx", re.I),
        ],
    },
    {
        "category": "WAMP / websocket disconnect",
        "root_cause": "Real-time control channel lost between device and app server",
        "patterns": [
            re.compile(r"no WAMP connection|WAMP.*disconnect|websocket.*(?:close|error|disconnect)", re.I),
        ],
    },
    {
        "category": "TV power / standby / warm mode",
        "root_cause": "TV stuck in standby/warm mode or not responding to power commands",
        "patterns": [
            re.compile(r"warm mode|standby mode|power state", re.I),
            re.compile(r"RDC commands.*(?:Reboot|Restart|Sanitize).*(?:no effect|does not act|not appear in the logs)", re.I),
            re.compile(r"stvreboot.*(?:no effect|\[OK\])", re.I),
        ],
    },
    {
        "category": "HDMI / input switching",
        "root_cause": "Wrong HDMI input or external source switching failure documented in logs",
        "patterns": [
            re.compile(r"HDMI.*(?:switch|input|not switching)|input source.*fail", re.I),
        ],
    },
    {
        "category": "Channel / tuner lock failure",
        "root_cause": "Coax signal or tuner lock failure documented in log output",
        "patterns": [
            re.compile(r"TVGuide:|channel_changed|tuner.*fail|video never lock|HCAP_RESULT_FAILURE", re.I),
            re.compile(r"channel.*not tuning|signal-related.*log", re.I),
        ],
    },
    {
        "category": "Firmware mismatch / update failure",
        "root_cause": "Outdated or mismatched LG firmware blocking normal operation",
        "patterns": [
            re.compile(r"firmware.*(?:should be|mismatch|outdated)|cpuVersion|hcapVersion|ptcVersion", re.I),
        ],
    },
    {
        "category": "FocusService / JS TypeError",
        "root_cause": "Front-end JavaScript error breaking UI interaction",
        "patterns": [
            re.compile(r"FocusService.*TypeError|querySelectorAll.*undefined", re.I),
        ],
    },
    {
        "category": "Script / resource load failure",
        "root_cause": "Failed to load JS/CSS assets or app bundle",
        "patterns": [
            re.compile(r"FAILED:\s*[1-9]|script.*fail|loadScript.*fail|application is not available", re.I),
        ],
    },
    {
        "category": "Audio path / pillow speaker (log)",
        "root_cause": "Audio routing or pillow speaker issue documented in log analysis",
        "patterns": [
            re.compile(r"audio mode \d+|mute_on_tv_input|pillow speaker.*(?:log|static|wall plate)", re.I),
        ],
    },
    {
        "category": "Reboot / restart loop",
        "root_cause": "Device stuck in boot loop or repeated uncommanded reboots",
        "patterns": [
            re.compile(r"reboot loop|restart loop|crash loop|keeps reboot|rebooted themselves", re.I),
        ],
    },
    {
        "category": "HL7 / ADT integration",
        "root_cause": "HL7/ADT feed unreachable or service down on integration port",
        "patterns": [
            re.compile(r"getwell_hoi_adt|HL7 ADT|Can't connect to \d+\.\d+\.\d+\.\d+:14971", re.I),
        ],
    },
    {
        "category": "Exception / stack trace",
        "root_cause": "Unhandled application exception surfaced in logs",
        "patterns": [
            re.compile(r"Exception|Traceback|at com\.gwn\.|java\.lang\.", re.I),
        ],
    },
    {
        "category": "Pasted log ERROR lines",
        "root_cause": "Generic error-level log output requiring deeper triage",
        "patterns": [
            re.compile(r"\[error\]|\[ERROR\]| level=ERROR ", re.I),
            re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}.*\[(?:log|error|warn)\].*(?:error|fail|exception)", re.I),
        ],
    },
]


def load_issues_index() -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for path in sorted(SOURCES_DIR.glob("*/issues.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for issue in data.get("issues") or []:
            key = issue.get("key")
            if key and key not in index:
                index[key] = issue
    return index


def split_comments(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    parts = re.split(r"\n---\n", raw)
    bodies: list[str] = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if part.startswith("["):
            m = re.match(r"^\[[^\]]+\]\s[^:\n]+:\n?", part)
            if m:
                part = part[m.end() :].strip()
        bodies.append(part)
    return bodies


def extract_log_evidence(comments: list[str]) -> tuple[str, list[str]]:
    """Return combined evidence text and list of evidence sources per comment."""
    evidence_chunks: list[str] = []
    sources: list[str] = []

    for comment in comments:
        if ATTACHMENT_ONLY.match(comment.strip()):
            continue

        comment_evidence: list[str] = []

        # Code blocks are almost always pasted log/server output
        for block in CODE_BLOCK.findall(comment):
            block = block.strip()
            if block and (LOG_SIGNATURE.search(block) or LOG_ANALYSIS_PHRASES.search(block)):
                comment_evidence.append(block)

        # Explicit log analysis in prose
        if LOG_ANALYSIS_PHRASES.search(comment):
            comment_evidence.append(comment)

        # Inline log signatures outside generic collection-only comments
        has_signature = bool(LOG_SIGNATURE.search(comment))
        has_collection_only = bool(GENERIC_COLLECTION.search(comment)) and not has_signature
        if has_signature and not has_collection_only:
            # Prefer lines containing signatures
            sig_lines = [
                ln for ln in comment.splitlines() if LOG_SIGNATURE.search(ln) or LOG_ANALYSIS_PHRASES.search(ln)
            ]
            if sig_lines:
                comment_evidence.append("\n".join(sig_lines))
            elif not LOG_ANALYSIS_PHRASES.search(comment):
                comment_evidence.append(comment)

        if comment_evidence:
            joined = "\n\n".join(comment_evidence)
            evidence_chunks.append(joined)
            if LOG_ANALYSIS_PHRASES.search(joined):
                sources.append("explicit_analysis")
            if any(LOG_SIGNATURE.search(c) for c in comment_evidence):
                sources.append("log_signature")
            if any(CODE_BLOCK.search(c) for c in [comment]):
                sources.append("code_block")

    return "\n\n".join(evidence_chunks), sources


def categorize_text(text: str) -> list[str]:
    matched: list[str] = []
    for rule in CATEGORY_RULES:
        for pattern in rule["patterns"]:
            if pattern.search(text):
                matched.append(rule["category"])
                break
    if not matched and LOG_ANALYSIS_PHRASES.search(text):
        matched.append("Explicit log review (uncategorized)")
    return matched


def snippet_for_category(text: str, category: str, max_len: int = 180) -> str:
    if category == "Explicit log review (uncategorized)":
        m = LOG_ANALYSIS_PHRASES.search(text)
        if m:
            start = max(0, m.start() - 40)
            end = min(len(text), m.end() + 100)
            return text[start:end].replace("\n", " ").strip()[:max_len]
        return text[:max_len].replace("\n", " ")
    for rule in CATEGORY_RULES:
        if rule["category"] != category:
            continue
        for pattern in rule["patterns"]:
            m = pattern.search(text)
            if m:
                start = max(0, m.start() - 50)
                end = min(len(text), m.end() + 80)
                snippet = text[start:end].replace("\n", " ").strip()
                return snippet[: max_len - 3] + "..." if len(snippet) > max_len else snippet
    return ""


def root_cause_for(category: str) -> str:
    if category == "Explicit log review (uncategorized)":
        return "Support documented log review without matching a known error signature"
    for rule in CATEGORY_RULES:
        if rule["category"] == category:
            return rule["root_cause"]
    return "Unknown"


def build_observations(
    ranked: list[tuple[str, int]],
    substantive_count: int,
    total_analyzed: int,
    cross_patterns: list[dict[str, Any]],
) -> list[str]:
    obs: list[str] = []
    if ranked:
        top_cat, top_count = ranked[0]
        obs.append(
            f"Highest-volume documented finding: {top_cat} ({top_count} tickets, "
            f"{round(100 * top_count / substantive_count, 1)}% of substantive tickets)."
        )
    obs.append(
        f"Only {round(100 * substantive_count / total_analyzed, 1)}% of log-attached tickets "
        f"({substantive_count}/{total_analyzed}) contain support-documented log findings in comments; "
        "the remaining ~95% only note log collection or attach files without analysis."
    )
    hcap = next((c for cat, c in ranked if "HCAP" in cat), 0)
    pls = next((c for cat, c in ranked if "401" in cat or "PLS" in cat), 0)
    if hcap or pls:
        obs.append(
            f"Auth/registration ({pls}) and HCAP command failures ({hcap}) are distinct recurring "
            "failure modes often called out explicitly in T2 comments with pasted log lines."
        )
    nginx = next((c for cat, c in ranked if "nginx" in cat.lower()), 0)
    if nginx:
        obs.append(
            f"Nginx/upstream failures ({nginx} tickets) reference VLS server reboots and DNS resolution "
            "timing — typically requiring manual nginx restart after maintenance."
        )
    power = next((c for cat, c in ranked if "power / standby" in cat.lower()), 0)
    if power:
        obs.append(
            f"Power/standby/warm-mode findings ({power} tickets) often show TVs alive in MC but "
            "ignoring RDC reboot commands — a hardware or HCAP-layer control issue."
        )
    for item in cross_patterns[:3]:
        themes = item.get("top_themes") or []
        if themes:
            obs.append(
                f"{item['category']} clusters under '{themes[0]['theme']}' ({themes[0]['count']} tickets)."
            )
    return obs


def render_markdown(result: dict[str, Any]) -> str:
    s = result["summary"]
    lines = [
        "# Comment Log Findings Analysis",
        "",
        "Analysis of Jira ticket **comments** for support-documented log findings across tickets "
        "with `.log` attachments. Generic \"downloaded/grabbed logs\" narratives without technical "
        "findings were excluded.",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Total tickets analyzed | {s['total_tickets_analyzed']} |",
        f"| Matched in source JSON | {s['tickets_matched_in_sources']} |",
        f"| **Substantive log findings in comments** | **{s['tickets_with_substantive_log_findings']}** |",
        f"| % of analyzed tickets | {s['pct_substantive_of_analyzed']}% |",
        f"| Explicit 'logs show/indicate' language | {s['tickets_with_explicit_log_analysis_language']} |",
        f"| Contain pasted log lines / code blocks | {s['tickets_with_pasted_log_content']} |",
        f"| Multiple error categories per ticket | {s['tickets_with_multiple_categories']} |",
        "",
        "## Top 15 Error Categories",
        "",
        "| Category | Count | % Substantive | Suspected Root Cause | Example Keys |",
        "|---|---:|---:|---|---|",
    ]
    for item in result["top_error_categories"]:
        keys = ", ".join(item["example_keys"])
        rc = item["suspected_root_cause"].replace("|", "\\|")
        lines.append(
            f"| {item['category']} | {item['count']} | {item['pct_of_substantive']}% | {rc} | {keys} |"
        )

    lines.extend(["", "## Notable Cross-Theme Patterns", ""])
    for item in result["cross_theme_patterns"]:
        themes = ", ".join(f"{t['theme']} ({t['count']})" for t in item["top_themes"])
        lines.append(f"- **{item['category']}**: {themes}")

    lines.extend(["", "## Notable Observations", ""])
    for obs in result["notable_observations"]:
        lines.append(f"- {obs}")

    lines.extend(["", "## Example Snippets (Top Categories)", ""])
    for item in result["top_error_categories"][:10]:
        snip = (item.get("example_snippet") or "").replace("|", "\\|")
        if snip:
            lines.append(f"### {item['category']}")
            lines.append(f"> {snip}")
            lines.append("")

    return "\n".join(lines) + "\n"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    with TICKETS_CSV.open(newline="", encoding="utf-8") as f:
        ticket_rows = list(csv.DictReader(f))

    issues_index = load_issues_index()
    total_analyzed = len(ticket_rows)
    substantive_tickets: list[dict[str, Any]] = []
    category_ticket_keys: dict[str, list[str]] = defaultdict(list)
    category_snippets: dict[str, str] = {}

    for row in ticket_rows:
        key = row["key"]
        issue = issues_index.get(key)
        if not issue:
            continue

        comments = split_comments(issue.get("comments") or "")
        evidence_text, evidence_sources = extract_log_evidence(comments)
        if not evidence_text.strip():
            continue

        categories = categorize_text(evidence_text)
        if not categories:
            continue

        substantive_tickets.append(
            {
                "key": key,
                "summary": row.get("summary") or issue.get("summary"),
                "theme": row.get("theme"),
                "categories": categories,
                "evidence_sources": evidence_sources,
                "substantive_excerpt": evidence_text[:600],
            }
        )

        for cat in set(categories):
            if key not in category_ticket_keys[cat]:
                category_ticket_keys[cat].append(key)
            if cat not in category_snippets:
                category_snippets[cat] = snippet_for_category(evidence_text, cat)

    substantive_count = len(substantive_tickets)
    category_counts = Counter({cat: len(keys) for cat, keys in category_ticket_keys.items()})
    ranked = category_counts.most_common()

    top_categories = []
    for cat, count in ranked[:15]:
        pct = round(100 * count / substantive_count, 1) if substantive_count else 0
        top_categories.append(
            {
                "category": cat,
                "count": count,
                "pct_of_substantive": pct,
                "suspected_root_cause": root_cause_for(cat),
                "example_keys": category_ticket_keys[cat][:3],
                "example_snippet": category_snippets.get(cat, ""),
            }
        )

    theme_by_category: dict[str, Counter[str]] = defaultdict(Counter)
    for ticket in substantive_tickets:
        theme = ticket.get("theme") or "Unknown"
        for cat in ticket["categories"]:
            theme_by_category[cat][theme] += 1

    cross_patterns = [
        {
            "category": cat,
            "top_themes": [{"theme": t, "count": c} for t, c in theme_by_category[cat].most_common(3)],
        }
        for cat, _ in ranked[:10]
    ]

    result = {
        "summary": {
            "total_tickets_analyzed": total_analyzed,
            "tickets_matched_in_sources": sum(1 for r in ticket_rows if r["key"] in issues_index),
            "tickets_with_substantive_log_findings": substantive_count,
            "pct_substantive_of_analyzed": round(100 * substantive_count / total_analyzed, 1)
            if total_analyzed
            else 0,
            "tickets_with_explicit_log_analysis_language": sum(
                1 for t in substantive_tickets if "explicit_analysis" in t.get("evidence_sources", [])
            ),
            "tickets_with_pasted_log_content": sum(
                1
                for t in substantive_tickets
                if "code_block" in t.get("evidence_sources", []) or "log_signature" in t.get("evidence_sources", [])
            ),
            "tickets_with_multiple_categories": sum(1 for t in substantive_tickets if len(t["categories"]) > 1),
        },
        "top_error_categories": top_categories,
        "cross_theme_patterns": cross_patterns,
        "notable_observations": build_observations(ranked, substantive_count, total_analyzed, cross_patterns),
        "substantive_tickets_sample": substantive_tickets[:75],
    }

    out_json = OUT_DIR / "comment-log-findings.json"
    out_json.write_text(json.dumps(result, indent=2), encoding="utf-8")
    out_md = OUT_DIR / "comment-log-findings.md"
    out_md.write_text(render_markdown(result), encoding="utf-8")

    print(json.dumps({"ok": True, "json": str(out_json), "md": str(out_md), "summary": result["summary"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
