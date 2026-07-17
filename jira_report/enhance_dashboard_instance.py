"""Post-process a generated leadership dashboard for report-specific customizations."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jira_report.analyze import load_issues, parse_dt
from jira_report.dashboard_metrics import fmt_hours, is_open, parse_client_name, resolution_hours, resolve_client_account_code
from jira_report.issue_assessment import assess_issue
from jira_report.queries_file import load_leadership_input

FACILITY_RE = re.compile(r"^([A-Z0-9-]+)\s*:")
CLIENT_CODE_RE = re.compile(r"\(([A-Z0-9-]+)\)\s*$")
ACCOUNT_CODE_RE = re.compile(r'"([A-Z0-9-]+)\s*\[')

EXCLUDED_THEMES = {"Support Tier 1", "General Support", "Support / IT Help", "T2 Escalation"}

PROBLEM_TYPE_ORDER = [
    "Account Activation",
    "Password Reset",
    "Login / Access Failure",
    "Credentials / Username Request",
    "New Account / Provisioning",
    "Notification Opt-Out / Messaging Preferences",
    "Account Closure / Deactivation",
    "Loop Inquiry / General Info",
    "Patient Activity Request",
    "App / Software",
    "Other Reported Issue",
]

LOOP_PRODUCT_NAME = "Loop"

# Themes shown on the Loop-only dashboard (excludes TV, phone, HL7, monitoring, etc.)
LOOP_DASHBOARD_THEMES = frozenset(PROBLEM_TYPE_ORDER)

# Themes that are not Loop product concerns — excluded from charts and summaries
NON_LOOP_DASHBOARD_THEMES = frozenset({
    "Phone",
    "Patient Education / Content",
    "Integration / Interface / HL7",
    "Configuration / Setup",
    "Monitoring / Alerts",
    "TV / Entertainment",
    "Pillow Speaker / Call Bell",
    "Network / Connectivity",
    "Printing",
    "Device Hardware",
    "Rounds+ / Application",
    "Room Assignment / ADT",
    "Training / How-To",
    "Change Request",
    "T2 Escalation",
    *EXCLUDED_THEMES,
})

PROBLEM_TYPE_META: dict[str, dict[str, str]] = {
    "Account Activation": {
        "title": "Account Activation",
        "description": (
            "The user needs a Loop account activated or is completing first-time setup — "
            "activation link, new account enrollment, or \"Loop Account Activation\" workflows."
        ),
        "distinct_from": (
            "Password Reset: user already has an account but forgot the password or needs a reset email. "
            "Login / Access Failure: user tries to sign in with credentials they believe are correct."
        ),
    },
    "Password Reset": {
        "title": "Password Reset",
        "description": (
            "The user forgot their password, the reset link or email did not arrive, "
            "or they need a temporary password for an existing Loop account."
        ),
        "distinct_from": (
            "Account Activation: first-time account setup, not recovering an existing password. "
            "Credentials / Username Request: user needs username or both username and password supplied."
        ),
    },
    "Login / Access Failure": {
        "title": "Login / Access Failure",
        "description": (
            "The user cannot sign in to Loop — \"unable to log in\", \"access to Loop\", "
            "\"loop account access\" — when the issue is sign-in failure, not activation or reset."
        ),
        "distinct_from": (
            "Account Activation: setting up access for the first time. "
            "Password Reset: explicitly forgot password or reset workflow."
        ),
    },
    "Credentials / Username Request": {
        "title": "Credentials / Username Request",
        "description": (
            "The user needs their Loop username, password, or both — often summarized as "
            "\"Username/password\" without a specific reset or activation workflow."
        ),
        "distinct_from": (
            "Password Reset: reset email/link workflow. "
            "Login / Access Failure: credentials provided but login still fails."
        ),
    },
    "New Account / Provisioning": {
        "title": "New Account / Provisioning",
        "description": "No Loop account exists yet or a new account must be created or provisioned.",
        "distinct_from": "Account Activation: account exists but activation step is pending.",
    },
    "Account Closure / Deactivation": {
        "title": "Account Closure / Deactivation",
        "description": "Request to close, deactivate, or remove a Loop account.",
        "distinct_from": (
            "Notification Opt-Out: stop messages/notifications but may not require full account closure. "
            "Not an access or login problem — intentional account removal."
        ),
    },
    "Notification Opt-Out / Messaging Preferences": {
        "title": "Notification Opt-Out / Messaging Preferences",
        "description": (
            "Patient or client wants to stop receiving Loop messages, texts, emails, or notifications — "
            "or opt out of participating in Loop. Not a sign-in or access failure."
        ),
        "distinct_from": (
            "Login / Access Failure: user cannot sign in. "
            "Account Closure: explicit request to close or delete the account."
        ),
    },
    "Loop Inquiry / General Info": {
        "title": "Loop Inquiry / General Info",
        "description": "General questions about Loop — not a login, activation, or password issue.",
        "distinct_from": "Account-access categories above involve sign-in or account state changes.",
    },
    "Patient Activity Request": {
        "title": "Patient Activity Request",
        "description": "Hello Inbox or workflow requests about patient activity on Loop.",
        "distinct_from": "Not a standard account access or authentication issue.",
    },
    "App / Software": {
        "title": "Loop App / Software",
        "description": (
            "Loop application behavior — display issues, wrong reminders, meal ordering, "
            "or other Loop software defects (not account login or activation)."
        ),
        "distinct_from": "Account-access categories involve sign-in, activation, or password recovery.",
    },
    "Other Reported Issue": {
        "title": "Other Reported Issue",
        "description": "Loop tickets that do not match the account-access problem patterns above.",
        "distinct_from": "Review individual tickets — may include app, TV, or unrelated support.",
    },
}

JQL_THEME_LINKS: dict[str, str] = {
    "activation": "Account Activation",
    "password-reset": "Password Reset",
    "account-access-issues": "Login / Access Failure",
    "general-information": "Loop Inquiry / General Info",
}

# Curated roll-ups for team prioritization (not granular support categories)
PRIORITY_GROUPS: list[dict[str, Any]] = [
    {
        "id": "sign_in",
        "title": "Sign-in & Access Failures",
        "themes": ["Login / Access Failure", "Credentials / Username Request"],
        "priority": "high",
        "description": (
            "Users cannot sign in to Loop or lack working credentials. "
            "This is the largest recurring problem area in the portfolio."
        ),
        "team_action": (
            "See the breakdown below — this category splits into distinct user-reported "
            "problems, each with a different recommended fix."
        ),
    },
    {
        "id": "password_reset",
        "title": "Password Reset Failures",
        "themes": ["Password Reset"],
        "priority": "high",
        "description": (
            "Users forgot their password or the reset email/link workflow failed."
        ),
        "team_action": (
            "Audit password-reset email delivery, link validity, and the end-to-end "
            "self-service recovery path."
        ),
    },
    {
        "id": "activation",
        "title": "Account Activation & Onboarding",
        "themes": ["Account Activation", "New Account / Provisioning"],
        "priority": "medium",
        "description": (
            "First-time Loop account setup, activation links, and new account provisioning."
        ),
        "team_action": (
            "Improve activation UX and provisioning automation to reduce onboarding friction."
        ),
    },
    {
        "id": "app_defects",
        "title": "Loop Application Defects",
        "themes": ["App / Software"],
        "priority": "medium",
        "description": (
            "In-app behavior issues — display problems, wrong content, or Loop software defects "
            "(not authentication or account setup)."
        ),
        "team_action": (
            "Address recurring in-app defects that appear across multiple tickets."
        ),
    },
    {
        "id": "other",
        "title": "Other / Low Volume",
        "themes": [
            "Notification Opt-Out / Messaging Preferences",
            "Account Closure / Deactivation",
            "Loop Inquiry / General Info",
            "Patient Activity Request",
            "Other Reported Issue",
        ],
        "priority": "monitor",
        "description": "Remaining Loop tickets — valid but not widespread enough for dedicated investment.",
        "team_action": "Monitor only. Address ad hoc unless volume increases.",
    },
]

SIGN_IN_THEMES = frozenset({"Login / Access Failure", "Credentials / Username Request"})

ACCOUNT_TYPE_LABELS: dict[str, str] = {
    "patient": "Patient",
    "client_staff": "Client Staff",
    "other": "Unclassified",
}

THEME_TO_PROBLEM_LABEL: dict[str, str] = {
    "Login / Access Failure": "Access issues",
    "Credentials / Username Request": "Access issues",
    "Password Reset": "Password reset",
    "Account Activation": "Activation",
    "New Account / Provisioning": "Activation",
    "App / Software": "App / software",
    "Loop Inquiry / General Info": "General inquiry",
    "Patient Activity Request": "Patient activity",
    "Notification Opt-Out / Messaging Preferences": "Opt-out / messaging",
    "Account Closure / Deactivation": "Account closure",
    "Other Reported Issue": "Other",
}

_STAFF_ACCOUNT_RE = re.compile(
    r"\bstaff (?:account|loop|login|access|user|member|permissions?)\b|"
    r"\bloop staff\b|\bclinical staff\b|\bstaff issue\b|"
    r"/admin/practices/\d+/accounts/|"
    r"\bStaff Loop\b|\bStaff Account\b|\bStaff issue\b|"
    r"\bprovider.{0,20}loop\b|\bphysician.{0,20}loop\b|"
    r"\bdoctor.{0,20}(?:loop|access)\b|"
    r"\badd new user\b|\bnew user request\b|"
    r"\bpractice #\d+\b|\bsmart app\b|"
    r"\bcare team\b|\bpermissions\b.{0,30}loop|"
    r"\bCCMA\b|\bnurse.{0,20}loop\b|"
    r"\benrolling patient\b|\breach patients?\b.{0,20}loop|"
    r"\bHello Inbox:.*Staff\b",
    re.I,
)

_PATIENT_ACCOUNT_RE = re.compile(
    r"\bpatient (?:account|is|was|called|states?|needs|wants|trying|portal)\b|"
    r"\bpatients loop\b|\bcalled patient\b|\breached the patient\b|"
    r"\bverified the patient\b|\bpatient.{0,25}(?:log(?:ging)?|sign(?:ing)?|activat|password|access)\b|"
    r"/admin/app_users/|"
    r"\bLoop ID:\s*\d+\b|"
    r"\bopt(?:ing)? out.{0,20}loop\b|\bclose.{0,15}loop account\b|"
    r"\bmychart\b|\bpatient portal\b",
    re.I,
)

_PATIENT_SUMMARY_RE = re.compile(
    r"^(?:Loop Account Access|Loop Account Activation|Access to Loop|Username/password|"
    r"Forgot password|Unable to access [Ll]oop|Unable to sign into loop|"
    r"Not able to (?:log|sign) into [Ll]oop|Unable to login to loop|"
    r"Can not log into Loop|No Loop account|Unable to activate account|"
    r"Loop Inquiry|Wrong Number|Trying to reach doctors office)",
    re.I,
)

_STAFF_SUMMARY_RE = re.compile(
    r"staff|provider|physician|doctor|new user|permissions|smart app|enrollment|"
    r"care plan|remove.{0,15}provider|add.{0,15}physician|clinical",
    re.I,
)

SIGN_IN_SUBGROUPS: list[dict[str, Any]] = [
    {
        "id": "access_request",
        "title": "General \"Access to Loop\" requests",
        "description": (
            "Tickets say \"Access to Loop\" or \"Loop account access\" but don't describe "
            "what failed — the user needs help without stating activation, password, or login error."
        ),
        "team_action": (
            "Add a guided troubleshooting path on the login screen: "
            "Need activation? Forgot password? Error when signing in? "
            "This pattern alone is ~45% of sign-in volume."
        ),
    },
    {
        "id": "login_fails",
        "title": "Login fails when signing in",
        "description": (
            "User tries to sign in but it fails — \"unable to login\", "
            "\"not able to log into loop account\", \"not able to sign in\"."
        ),
        "team_action": (
            "Investigate authentication failures and improve error messages so users "
            "know whether credentials are wrong, expired, or the account is inactive."
        ),
    },
    {
        "id": "missing_credentials",
        "title": "Missing username or password",
        "description": (
            "User doesn't know their Loop username and/or password — "
            "often summarized simply as \"Username/password\"."
        ),
        "team_action": (
            "Provide self-service username lookup and direct links to password reset "
            "or activation from the login page."
        ),
    },
    {
        "id": "other_sign_in",
        "title": "Other sign-in issues",
        "description": "Remaining sign-in tickets that don't match the patterns above.",
        "team_action": "Review samples periodically; promote new patterns if volume grows.",
    },
]

ACCESS_ISSUE_SUBGROUPS: list[dict[str, Any]] = [
    {
        "id": "missing_credentials",
        "title": "Missing username or password",
        "description": (
            "User doesn't know their Loop username and/or password — "
            "often summarized as \"Username/password\" or \"Help with username and password\"."
        ),
        "team_action": (
            "Provide self-service username lookup and direct links to password reset "
            "or activation from the login page."
        ),
    },
    {
        "id": "login_fails",
        "title": "Login fails when signing in",
        "description": (
            "User tries to sign in but it fails — \"unable to login\", "
            "\"not able to log into loop account\", \"cannot log in\"."
        ),
        "team_action": (
            "Investigate authentication failures and improve error messages so users "
            "know whether credentials are wrong, expired, or the account is inactive."
        ),
    },
    {
        "id": "vague_access_request",
        "title": "General \"Access to Loop\" request",
        "description": (
            "Tickets say \"Access to Loop\" or \"loop account access\" without describing "
            "what failed — user needs help but hasn't stated login error or missing credentials."
        ),
        "team_action": (
            "Add a guided troubleshooting path on the login screen: "
            "Need activation? Forgot password? Error when signing in?"
        ),
    },
    {
        "id": "patient_phone_support",
        "title": "Patient calling for access help",
        "description": (
            "Patient called support for help accessing Loop — phone-assisted login "
            "and education workflow."
        ),
        "team_action": (
            "Streamline phone support scripts and ensure patients are routed to "
            "activation vs. password reset vs. login troubleshooting quickly."
        ),
    },
    {
        "id": "staff_provider_access",
        "title": "Staff / provider access",
        "description": (
            "Clinical staff, provider, or practice user needs Loop access — "
            "permissions, SMART app, or staff account provisioning."
        ),
        "team_action": (
            "Review staff onboarding, practice admin permissions, and SMART app "
            "access paths separately from patient login flows."
        ),
    },
    {
        "id": "account_locked_out",
        "title": "Account locked out",
        "description": (
            "User locked out after too many failed login attempts — "
            "account unlock required before they can sign in."
        ),
        "team_action": (
            "Clarify lockout messaging and offer self-service unlock or faster "
            "support unlock workflow."
        ),
    },
    {
        "id": "other_access",
        "title": "Other access issues",
        "description": "Remaining access tickets — inquiries, opt-out, or edge cases.",
        "team_action": "Review samples periodically; promote new patterns if volume grows.",
    },
]

_STAFF_ACCESS_RE = re.compile(
    r"\bstaff (?:account|loop|login|access|user|member|permissions?)\b|"
    r"\bloop staff\b|\bclinical staff\b|\bstaff issue\b|"
    r"/admin/practices/\d+/accounts/|"
    r"\bStaff Loop\b|\bStaff Account\b|"
    r"\bprovider.{0,20}loop\b|\bphysician.{0,20}loop\b|"
    r"\bdoctor.{0,20}(?:loop|access)\b|"
    r"\bpractice #\d+\b|\bsmart app\b|"
    r"\bcare team\b|\bpermissions\b.{0,30}loop|"
    r"\bHello Inbox:.*Staff\b",
    re.I,
)

_LOCKED_OUT_RE = re.compile(
    r"locked out|account locked|lockout|lock.?out|"
    r"too many.{0,25}(?:failed )?login|account is locked|were locked|was locked|"
    r"unlocked (?:the )?(?:user|account|patient)",
    re.I,
)

_PATIENT_PHONE_RE = re.compile(
    r"patient (?:called|is calling|calling).*(?:access|help|assist)|"
    r"called patient.*(?:access|log|sign)|"
    r"patient is needing assistance",
    re.I,
)

_VAGUE_ACCESS_SUMMARY_RE = re.compile(
    r"^(?:Access to Loop|Loop Access|Loop account access|loop account access|"
    r"access to loop account|Loop Account Access)\.?$",
    re.I,
)


def is_loop_product_issue(issue: dict[str, Any]) -> bool:
    product = (issue.get("product") or "").strip()
    return not product or product.lower() == LOOP_PRODUCT_NAME.lower()


def is_loop_dashboard_theme(theme: str) -> bool:
    return theme in LOOP_DASHBOARD_THEMES


def filter_loop_issues_map(issues_map: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Keep Loop product tickets with Loop-relevant problem themes."""
    filtered: dict[str, dict[str, Any]] = {}
    for key, issue in issues_map.items():
        if not is_loop_product_issue(issue):
            continue
        theme = issue.get("theme") or "Other Reported Issue"
        if theme in NON_LOOP_DASHBOARD_THEMES:
            continue
        filtered[key] = issue
    return filtered


def build_loop_executive_summary(
    themes: list[dict[str, Any]],
    total: int,
    account_breakdown: dict[str, Any] | None = None,
) -> list[str]:
    lines = [f"{total:,} Loop tickets analyzed for prioritization."]
    if account_breakdown and account_breakdown.get("classified_count"):
        patient = account_breakdown["patient_count"]
        staff = account_breakdown["client_staff_count"]
        lines.append(
            f"Account type split: {patient:,} patient ({account_breakdown['patient_pct_of_classified']}%) "
            f"vs {staff:,} client staff ({account_breakdown['client_staff_pct_of_classified']}%)."
        )
    if themes:
        top = themes[0]
        lines.append(
            f"Highest-impact area: {top['name']} — {top['count']:,} tickets ({top.get('pct', 0)}% of portfolio)."
        )
        if len(themes) > 1:
            secondary = ", ".join(f"{t['name']} ({t['count']:,})" for t in themes[1:3])
            lines.append(f"Next focus areas: {secondary}.")
    return lines[:5]


def _strip_site_prefix(summary: str) -> str:
    return re.sub(r"^[A-Z0-9-]+:\s*", "", (summary or "").strip(), flags=re.I)


def _sign_in_classification_text(issue: dict[str, Any]) -> str:
    """Text used for sign-in sub-buckets — includes resolution notes in comments."""
    summary = _strip_site_prefix(issue.get("summary", "")).lower()
    parts = [
        summary,
        (issue.get("assessed_issue") or "")[:300],
        (issue.get("comments_preview") or "")[:1500],
        (issue.get("description") or "")[:500],
    ]
    return " ".join(parts).lower()


_LOGIN_FAIL_RE = re.compile(
    r"unable to (?:log|sign)|not able to (?:log|sign)|cannot log|can.?t log|"
    r"login failed|won.?t log|will not log|locked out|account locked|lockout|lock.?out|"
    r"too many.{0,25}(failed )?login|account is locked|were locked|was locked|"
    r"unlocked (?:the )?(?:user|account|patient)|locked (?:them|acct|themselves?)",
    re.I,
)

_MISSING_CREDENTIALS_RE = re.compile(
    r"username\s*/?\s*password|username and password|credentials|loop id|"
    r"don.?t know.{0,20}(password|credentials|username)",
    re.I,
)

_ACCESS_REQUEST_RE = re.compile(
    r"access to loop|loop access|loop account access|unable to access loop",
    re.I,
)


def classify_sign_in_subgroup(issue: dict[str, Any]) -> str:
    """Classify a sign-in ticket into an actionable sub-problem."""
    text = _sign_in_classification_text(issue)

    if _LOGIN_FAIL_RE.search(text):
        return "login_fails"
    if _MISSING_CREDENTIALS_RE.search(text):
        return "missing_credentials"
    if _ACCESS_REQUEST_RE.search(text):
        return "access_request"
    return "other_sign_in"


def is_access_issue(issue: dict[str, Any]) -> bool:
    """True when the ticket belongs in the Access issues high-impact category."""
    text = (issue.get("assessed_issue") or "").strip()
    if not text or len(text) < 8:
        return False
    return generalize_high_impact_label(text, issue.get("theme", "")) == "Access issues"


def classify_access_subgroup(issue: dict[str, Any]) -> str:
    """Classify an access-issue ticket into an actionable sub-problem."""
    text = _sign_in_classification_text(issue)
    summary = _strip_site_prefix(issue.get("summary", ""))

    if _STAFF_ACCESS_RE.search(text) or _STAFF_SUMMARY_RE.search(summary):
        return "staff_provider_access"
    if _LOCKED_OUT_RE.search(text):
        return "account_locked_out"
    if _PATIENT_PHONE_RE.search(text):
        return "patient_phone_support"
    if _MISSING_CREDENTIALS_RE.search(text) or re.search(
        r"help with username|username/password|username and password",
        text,
        re.I,
    ):
        return "missing_credentials"
    if _LOGIN_FAIL_RE.search(text) or re.search(
        r"they cannot login|unable to login|can not log into",
        text,
        re.I,
    ):
        return "login_fails"
    if _VAGUE_ACCESS_SUMMARY_RE.match(summary.strip()) or (
        _ACCESS_REQUEST_RE.search(text)
        and not _LOGIN_FAIL_RE.search(text)
        and not _MISSING_CREDENTIALS_RE.search(text)
    ):
        return "vague_access_request"
    return "other_access"


def build_access_breakdown(
    issues_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Break Access issues into actionable sub-problems."""
    access_keys = [
        key for key, issue in issues_map.items() if is_access_issue(issue)
    ]
    meta = {s["id"]: s for s in ACCESS_ISSUE_SUBGROUPS}
    buckets: dict[str, dict[str, Any]] = {
        s["id"]: {"issue_keys": [], "examples": Counter(), "subjects": Counter()}
        for s in ACCESS_ISSUE_SUBGROUPS
    }

    for key in access_keys:
        issue = issues_map.get(key)
        if not issue:
            continue
        sub_id = classify_access_subgroup(issue)
        bucket = buckets[sub_id]
        bucket["issue_keys"].append(key)
        assessed = (issue.get("assessed_issue") or "").strip()
        if assessed:
            bucket["examples"][assessed] += 1
        summary = _strip_site_prefix(issue.get("summary", ""))
        if summary:
            bucket["subjects"][summary] += 1

    total = len(access_keys) or 1
    results: list[dict[str, Any]] = []
    for spec in ACCESS_ISSUE_SUBGROUPS:
        bucket = buckets[spec["id"]]
        count = len(bucket["issue_keys"])
        if count == 0:
            continue
        results.append({
            "id": spec["id"],
            "title": spec["title"],
            "description": spec["description"],
            "team_action": spec["team_action"],
            "count": count,
            "pct_of_access": round(100 * count / total, 1),
            "issue_keys": bucket["issue_keys"],
            "examples": [t for t, _ in bucket["examples"].most_common(2)],
            "top_subjects": [
                f"{t} ({c}×)" for t, c in bucket["subjects"].most_common(3)
            ],
        })
    return results


def classify_loop_account_type(issue: dict[str, Any]) -> str:
    """Classify whether the Loop account in question is patient or client staff."""
    summary = issue.get("summary", "")
    stripped = _strip_site_prefix(summary)
    text = " ".join([
        summary,
        issue.get("description", ""),
        issue.get("comments_preview", ""),
    ])
    staff = bool(_STAFF_ACCOUNT_RE.search(text)) or bool(_STAFF_SUMMARY_RE.search(stripped))
    patient = bool(_PATIENT_ACCOUNT_RE.search(text)) or bool(_PATIENT_SUMMARY_RE.match(stripped))

    if staff and not patient:
        return "client_staff"
    if patient and not staff:
        return "patient"
    if staff and patient:
        if _STAFF_SUMMARY_RE.search(stripped):
            return "client_staff"
        if _PATIENT_SUMMARY_RE.match(stripped):
            return "patient"
        return "client_staff" if _STAFF_ACCOUNT_RE.search(text) else "patient"
    if re.search(
        r"log(?:ging)?|sign(?:ing)?|access|password|activat|username",
        stripped,
        re.I,
    ):
        return "patient"
    return "other"


def problem_label_for_issue(issue: dict[str, Any]) -> str:
    """General problem label for account-type cards and summaries."""
    assessed = (issue.get("assessed_issue") or "").strip()
    theme = issue.get("theme") or "Other Reported Issue"
    if assessed and len(assessed) >= 8:
        return generalize_high_impact_label(assessed, theme)
    return THEME_TO_PROBLEM_LABEL.get(theme, "Other")


def build_account_type_breakdown(
    issues_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Patient vs client staff account issue counts and problem cross-tabs."""
    buckets: dict[str, dict[str, Any]] = {
        key: {
            "id": key,
            "label": ACCOUNT_TYPE_LABELS[key],
            "count": 0,
            "open_count": 0,
            "issue_keys": [],
            "by_problem": Counter(),
        }
        for key in ACCOUNT_TYPE_LABELS
    }

    for key, issue in issues_map.items():
        account_type = classify_loop_account_type(issue)
        issue["account_type"] = account_type
        bucket = buckets[account_type]
        bucket["count"] += 1
        bucket["issue_keys"].append(key)
        if is_open(issue.get("status", "")):
            bucket["open_count"] += 1
        bucket["by_problem"][problem_label_for_issue(issue)] += 1

    total = len(issues_map) or 1
    types = []
    for type_id in ("patient", "client_staff", "other"):
        bucket = buckets[type_id]
        types.append({
            "id": type_id,
            "label": bucket["label"],
            "count": bucket["count"],
            "pct": round(100 * bucket["count"] / total, 1),
            "open_count": bucket["open_count"],
            "open_rate_pct": round(100 * bucket["open_count"] / bucket["count"], 1)
            if bucket["count"]
            else 0.0,
            "issue_keys": bucket["issue_keys"],
            "by_problem": [
                {"problem": problem, "count": count}
                for problem, count in bucket["by_problem"].most_common(5)
            ],
        })

    patient_count = buckets["patient"]["count"]
    staff_count = buckets["client_staff"]["count"]
    unclassified_count = buckets["other"]["count"]
    classified = patient_count + staff_count
    return {
        "types": types,
        "total": len(issues_map),
        "classified_count": classified,
        "unclassified_count": unclassified_count,
        "patient_count": patient_count,
        "client_staff_count": staff_count,
        "patient_pct_of_classified": round(100 * patient_count / classified, 1) if classified else 0,
        "client_staff_pct_of_classified": round(100 * staff_count / classified, 1) if classified else 0,
    }


def build_sign_in_breakdown(
    issues_map: dict[str, dict[str, Any]],
    sign_in_keys: list[str],
) -> list[dict[str, Any]]:
    """Break the sign-in bucket into actionable sub-problems."""
    meta = {s["id"]: s for s in SIGN_IN_SUBGROUPS}
    buckets: dict[str, dict[str, Any]] = {
        s["id"]: {"issue_keys": [], "examples": Counter(), "subjects": Counter()}
        for s in SIGN_IN_SUBGROUPS
    }

    for key in sign_in_keys:
        issue = issues_map.get(key)
        if not issue:
            continue
        sub_id = classify_sign_in_subgroup(issue)
        buckets[sub_id]["issue_keys"].append(key)
        assessed = (issue.get("assessed_issue") or "").strip()
        if assessed:
            buckets[sub_id]["examples"][assessed] += 1
        summary = _strip_site_prefix(issue.get("summary", ""))
        if summary:
            buckets[sub_id]["subjects"][summary] += 1

    total = len(sign_in_keys) or 1
    results: list[dict[str, Any]] = []
    for spec in SIGN_IN_SUBGROUPS:
        bucket = buckets[spec["id"]]
        count = len(bucket["issue_keys"])
        if count == 0:
            continue
        results.append({
            "id": spec["id"],
            "title": spec["title"],
            "description": spec["description"],
            "team_action": spec["team_action"],
            "count": count,
            "pct_of_sign_in": round(100 * count / total, 1),
            "issue_keys": bucket["issue_keys"],
            "examples": [t for t, _ in bucket["examples"].most_common(2)],
            "top_subjects": [
                f"{t} ({c}×)" for t, c in bucket["subjects"].most_common(3)
            ],
        })
    return results


def _theme_to_group_id(theme: str) -> str:
    for group in PRIORITY_GROUPS:
        if theme in group["themes"]:
            return group["id"]
    return "other"


def build_priority_summaries(
    issues_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Roll granular themes into priority buckets with examples."""
    total = len(issues_map) or 1
    buckets: dict[str, dict[str, Any]] = {
        g["id"]: {
            **g,
            "count": 0,
            "open_count": 0,
            "issue_keys": [],
            "examples": Counter(),
            "subjects": Counter(),
        }
        for g in PRIORITY_GROUPS
    }

    for key, issue in issues_map.items():
        theme = issue.get("theme") or "Other Reported Issue"
        group_id = _theme_to_group_id(theme)
        bucket = buckets[group_id]
        bucket["count"] += 1
        bucket["issue_keys"].append(key)
        if is_open(issue.get("status", "")):
            bucket["open_count"] += 1
        assessed = (issue.get("assessed_issue") or "").strip()
        if assessed:
            bucket["examples"][assessed] += 1
        summary = (issue.get("summary") or "").strip()
        if summary:
            bucket["subjects"][summary] += 1

    results: list[dict[str, Any]] = []
    for group in PRIORITY_GROUPS:
        bucket = buckets[group["id"]]
        if bucket["count"] == 0:
            continue
        entry: dict[str, Any] = {
            "id": group["id"],
            "title": group["title"],
            "priority": group["priority"],
            "description": group["description"],
            "team_action": group["team_action"],
            "count": bucket["count"],
            "pct": round(100 * bucket["count"] / total, 1),
            "open_count": bucket["open_count"],
            "issue_keys": bucket["issue_keys"],
            "examples": [text for text, _ in bucket["examples"].most_common(3)],
            "sample_subjects": [
                f"{text} ({count}×)" for text, count in bucket["subjects"].most_common(3)
            ],
        }
        if group["id"] == "sign_in":
            entry["breakdown"] = build_sign_in_breakdown(issues_map, bucket["issue_keys"])
        results.append(entry)
    return results


def build_priority_themes(
    issues_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Theme bar data using the same priority roll-ups."""
    summaries = build_priority_summaries(issues_map)
    keyed_issues: dict[str, list[str]] = {s["id"]: s["issue_keys"] for s in summaries}
    return [
        {
            "name": s["title"],
            "count": s["count"],
            "pct": s["pct"],
            "issue_keys": keyed_issues.get(s["id"], []),
            "examples": s["examples"],
            "priority": s["priority"],
        }
        for s in summaries
        if s["id"] != "other" or s["count"] > 0
    ]


def _extract_data_json(html: str) -> tuple[str, int, int]:
    """Return (json_text, start_index, end_index) for the DATA object."""
    marker = "const DATA = "
    start = html.find(marker)
    if start < 0:
        raise ValueError("Could not find embedded DATA in dashboard HTML")
    json_start = start + len(marker)
    if html[json_start] != "{":
        raise ValueError("DATA payload does not start with '{'")
    depth = 0
    in_string = False
    escape = False
    for idx in range(json_start, len(html)):
        ch = html[idx]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                json_end = idx + 1
                term_end = json_end + 1 if html[json_end : json_end + 1] == ";" else json_end
                return html[json_start:json_end], json_start, term_end
    raise ValueError("Unterminated DATA JSON object")


def _replace_data_json(html: str, data: dict[str, Any]) -> str:
    _, json_start, json_end = _extract_data_json(html)
    payload = _json_for_script(data)
    return html[:json_start] + payload + ";" + html[json_end:]


def build_facility_map(queries_path: Path) -> dict[str, dict[str, str]]:
    """Map facility codes (summary prefix) to client query metadata from JQL."""
    inp = load_leadership_input(queries_path)
    mapping: dict[str, dict[str, str]] = {}
    for query in inp.queries:
        if not query.jql or not re.search(r"\bAccount\b", query.jql, re.I):
            continue
        _, client_code = resolve_client_account_code(query.name, query.jql)
        if not client_code:
            client_code = query.name
        for match in ACCOUNT_CODE_RE.finditer(query.jql):
            facility = match.group(1)
            mapping[facility] = {
                "name": query.name,
                "code": client_code,
                "id": re.sub(r"[^a-z0-9]+", "-", query.name.lower()).strip("-"),
            }
    return mapping


def derive_client_stats(
    issues: list[dict[str, str]],
    facility_map: dict[str, dict[str, str]],
) -> list[dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}

    def bucket(client: dict[str, str]) -> dict[str, Any]:
        key = client["name"]
        if key not in stats:
            client_name, _ = parse_client_name(client["name"])
            stats[key] = {
                "name": client["name"],
                "code": client["code"],
                "client_name": client_name,
                "id": client["id"],
                "count": 0,
                "open_count": 0,
                "closed_count": 0,
                "high_priority": 0,
                "open_rate_pct": 0.0,
                "median_resolution_hours": 0.0,
                "median_resolution_label": "—",
                "top_theme": "",
                "risk": "low",
                "issue_keys": [],
                "is_client_account": True,
                "derived": True,
            }
        return stats[key]

    for issue in issues:
        summary = issue.get("summary", "")
        match = FACILITY_RE.match(summary)
        facility = match.group(1) if match else ""
        if facility and facility in facility_map:
            client = facility_map[facility]
        elif facility:
            client = {
                "name": f"{facility} (site)",
                "code": facility,
                "id": facility.lower(),
            }
        else:
            client = {
                "name": "Unattributed",
                "code": "—",
                "id": "unattributed",
            }
        row = bucket(client)
        key = issue.get("key", "")
        row["count"] += 1
        if key:
            row["issue_keys"].append(key)
        if is_open(issue.get("status", "")):
            row["open_count"] += 1
        else:
            row["closed_count"] += 1
        priority = (issue.get("priority") or "").lower()
        if priority in {"blocker", "critical", "highest", "high", "major", "1", "2"}:
            row["high_priority"] += 1

    issues_by_key = {i.get("key", ""): i for i in issues if i.get("key")}
    for row in stats.values():
        if row["count"]:
            row["open_rate_pct"] = round(100 * row["open_count"] / row["count"], 1)
        rh = sorted(
            h for k in row["issue_keys"]
            if (h := resolution_hours(issues_by_key[k])) is not None
        )
        if rh:
            median = rh[len(rh) // 2]
            row["median_resolution_hours"] = median
            row["median_resolution_label"] = fmt_hours(median)
        theme_counts: Counter[str] = Counter()
        for k in row["issue_keys"]:
            theme = assess_issue(issues_by_key[k]).theme
            if theme not in EXCLUDED_THEMES:
                theme_counts[theme] += 1
        row["top_theme"] = theme_counts.most_common(1)[0][0] if theme_counts else ""
        open_rate = row["open_rate_pct"]
        if row["count"] >= 500 and open_rate > 20:
            row["risk"] = "high"
        elif row["count"] >= 200 or open_rate > 30 or row["high_priority"] >= 10:
            row["risk"] = "medium"

    ranked = sorted(stats.values(), key=lambda r: r["count"], reverse=True)
    return [r for r in ranked if r["name"] != "Unattributed" or r["count"] > 0]


HIGH_IMPACT_CATEGORIES: list[tuple[str, str]] = [
    (
        r"(?:did not|didn't|not|never)\s+(?:send|receive|get|arrive).*(?:password|reset).*(?:email|link)|"
        r"(?:password|reset).*(?:email|link).*(?:did not|didn't|not)\s+(?:send|receive|arrive)|"
        r"forgot password option did not send|reset email did not|password reset email not",
        "Didn't receive password",
    ),
    (
        r"(?:did not|didn't|not|never)\s+(?:send|receive|get|arrive).*(?:activation|activate).*(?:email|link)|"
        r"(?:activation|activate).*(?:email|link).*(?:did not|didn't|not)\s+(?:send|receive|arrive)|"
        r"activation (?:email|link).*(?:not received|not send|did not send)",
        "Didn't receive activation email",
    ),
    (r"\bforgot password\b", "Forgot password"),
    (r"\bpassword reset\b|\breset password\b|\breset link\b", "Password reset"),
    (
        r"\bactivation\b|\bactivate\b|\bactivating\b|"
        r"first.?time setup|new loop account|new account|provisioning",
        "Activation",
    ),
    (
        r"\baccess to loop\b|\bcannot log|\bcan.?t log|\bunable to log|\bnot able to log|"
        r"\bunable to sign|\bnot able to sign|\bcannot sign|\blogin fail|\blog into loop|"
        r"\bsign into loop|\blocked out\b|\baccount locked\b|\busername\s*/?\s*password\b|"
        r"\bcredentials\b|\baccess issue|\bneeds access\b|\bloop access\b|\bloop id\b",
        "Access issues",
    ),
]

_THEME_CATEGORY_FALLBACK: dict[str, str] = {
    "Login / Access Failure": "Access issues",
    "Credentials / Username Request": "Access issues",
    "Password Reset": "Password reset",
    "Account Activation": "Activation",
    "New Account / Provisioning": "Activation",
    "App / Software": "Access issues",
}

ASSESSED_CATEGORY_ORDER: list[str] = [
    "Access issues",
    "Activation",
    "Forgot password",
    "Password reset",
    "Didn't receive password",
    "Didn't receive activation email",
    "Other issue",
]


def generalize_high_impact_label(text: str, theme: str = "") -> str:
    """Map assessed-issue text to broad high-impact category labels."""
    s = re.sub(r"\s+", " ", (text or "").strip())
    if not s:
        return _THEME_CATEGORY_FALLBACK.get(theme, "Other issue")

    s = re.sub(r"^[A-Z0-9-]+:\s*", "", s)
    s = re.sub(
        r"^(?:sign into|log into|access to)\s+loop account\s+[A-Z0-9-]+:\s*",
        "",
        s,
        flags=re.I,
    )
    lower = s.lower()

    for pattern, label in HIGH_IMPACT_CATEGORIES:
        if re.search(pattern, lower):
            return label

    return _THEME_CATEGORY_FALLBACK.get(theme, "Other issue")


def normalize_assessed_label(text: str, theme: str = "") -> str:
    """Short category label for recurring-issue charts."""
    return generalize_high_impact_label(text, theme)


def build_assessed_issue_chart(issues_map: dict[str, dict[str, Any]], *, limit: int = 20) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    keys_by_label: dict[str, list[str]] = defaultdict(list)
    themes_by_label: dict[str, str] = {}
    examples_by_label: dict[str, str] = {}

    for key, issue in issues_map.items():
        theme = issue.get("theme") or ""
        if theme in EXCLUDED_THEMES or theme in NON_LOOP_DASHBOARD_THEMES:
            continue
        if theme not in LOOP_DASHBOARD_THEMES:
            continue
        text = (issue.get("assessed_issue") or "").strip()
        if not text or len(text) < 8:
            continue
        label = normalize_assessed_label(text, theme)
        counts[label] += 1
        keys_by_label[label].append(key)
        themes_by_label[label] = theme
        examples_by_label.setdefault(label, text)

    total = sum(counts.values()) or 1
    ordered_labels = sorted(
        counts.keys(),
        key=lambda label: (
            ASSESSED_CATEGORY_ORDER.index(label)
            if label in ASSESSED_CATEGORY_ORDER
            else len(ASSESSED_CATEGORY_ORDER),
            -counts[label],
            label,
        ),
    )
    return [
        {
            "name": label,
            "full_name": examples_by_label[label],
            "theme": themes_by_label[label],
            "count": counts[label],
            "pct": round(100 * counts[label] / total, 1),
            "issue_keys": keys_by_label[label],
        }
        for label in ordered_labels[:limit]
    ]


def build_substantive_themes(issues_map: dict[str, dict[str, Any]], *, limit: int = 15) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    keys_by_theme: dict[str, list[str]] = defaultdict(list)
    examples: dict[str, list[str]] = defaultdict(list)

    for key, issue in issues_map.items():
        theme = issue.get("theme") or ""
        if theme in EXCLUDED_THEMES or theme in NON_LOOP_DASHBOARD_THEMES:
            continue
        if theme not in LOOP_DASHBOARD_THEMES:
            continue
        if not theme:
            continue
        counts[theme] += 1
        keys_by_theme[theme].append(key)
        assessed = (issue.get("assessed_issue") or "").strip()
        if assessed and assessed not in examples[theme]:
            examples[theme].append(assessed)

    total = sum(counts.values()) or 1
    return [
        {
            "name": theme,
            "count": count,
            "pct": round(100 * count / total, 1),
            "issue_keys": keys_by_theme[theme],
            "examples": examples[theme][:5],
        }
        for theme, count in counts.most_common(limit)
    ]


def build_resolution_buckets(issues_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    labels = ["< 1 hour", "1–24 hours", "1–3 days", "3–7 days", "7+ days"]
    bounds = [1, 24, 72, 168]
    buckets = {label: [] for label in labels}

    for key, issue in issues_map.items():
        hours = issue.get("resolution_hours")
        if hours is None:
            continue
        if hours < bounds[0]:
            buckets[labels[0]].append(key)
        elif hours < bounds[1]:
            buckets[labels[1]].append(key)
        elif hours < bounds[2]:
            buckets[labels[2]].append(key)
        elif hours < bounds[3]:
            buckets[labels[3]].append(key)
        else:
            buckets[labels[4]].append(key)

    return [{"name": label, "count": len(keys), "issue_keys": keys} for label, keys in buckets.items()]


def build_weekly_trend(issues_map: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    weekly: Counter[str] = Counter()
    for issue in issues_map.values():
        created = parse_dt(issue.get("created", ""))
        if created:
            iso = created.isocalendar()
            weekly[f"{iso.year}-W{iso.week:02d}"] += 1
    return [{"week": week, "count": count} for week, count in sorted(weekly.items())]


def _client_chart_label(client: dict[str, Any]) -> str:
    """Display label for client charts — account name with code, truncated when needed."""
    from jira_report.dashboard_metrics import client_chart_label

    return client_chart_label(
        client.get("name") or "",
        client.get("code") or "",
    )


def build_status_by_client(
    derived_clients: list[dict[str, Any]],
    issues_map: dict[str, dict[str, Any]],
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Top clients by volume with open/closed counts; excludes the Unattributed bucket."""
    ranked = [
        c for c in derived_clients
        if c.get("name") != "Unattributed" and c.get("count", 0) > 0
    ]
    rows = []
    for client in ranked[:limit]:
        open_c = closed_c = 0
        for key in client.get("issue_keys", []):
            issue = issues_map.get(key, {})
            if is_open(issue.get("status", "")):
                open_c += 1
            else:
                closed_c += 1
        rows.append({
            "name": _client_chart_label(client),
            "open": open_c,
            "closed": closed_c,
            "issue_keys": client.get("issue_keys", []),
        })
    return rows


def load_primary_issues(output_dir: Path) -> list[dict[str, str]]:
    candidates = [
        output_dir / "sources" / "total-created-issues" / "issues.csv",
        output_dir / "sources" / "account-access-issues" / "issues.csv",
    ]
    for path in candidates:
        if path.exists() and path.stat().st_size > 100:
            rows = load_issues(path)
            if rows:
                return rows
    return []


def build_jql_query_refs(queries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cross-reference JQL query counts with assessed problem themes."""
    refs = []
    for query in queries:
        theme = JQL_THEME_LINKS.get(query.get("id", ""))
        if not theme:
            continue
        refs.append({
            "query_id": query.get("id", ""),
            "query_name": query.get("name", ""),
            "theme": theme,
            "jql_count": query.get("count", 0),
        })
    return refs


def enhance_data(data: dict[str, Any], output_dir: Path, queries_path: Path) -> dict[str, Any]:
    facility_map = build_facility_map(queries_path)
    csv_issues = load_primary_issues(output_dir)
    derived_clients = derive_client_stats(csv_issues, facility_map) if csv_issues else []

    issues_map = data.get("issues") or {}
    loop_issues = filter_loop_issues_map(issues_map)
    account_type_breakdown = build_account_type_breakdown(loop_issues)
    loop_themes = build_priority_themes(loop_issues)
    priority_summaries = build_priority_summaries(loop_issues)
    sign_in_breakdown = next(
        (s.get("breakdown", []) for s in priority_summaries if s["id"] == "sign_in"),
        [],
    )
    access_breakdown = build_access_breakdown(loop_issues)
    access_issue_count = sum(item["count"] for item in access_breakdown)

    data["dashboard_customization"] = "loop_legacy"
    data["account_type_breakdown"] = account_type_breakdown
    data["account_type_labels"] = ACCOUNT_TYPE_LABELS
    data["loop_product"] = LOOP_PRODUCT_NAME
    data["loop_dashboard_themes"] = list(PROBLEM_TYPE_ORDER)
    data["priority_groups"] = PRIORITY_GROUPS
    data["priority_summaries"] = priority_summaries
    data["sign_in_breakdown"] = sign_in_breakdown
    data["sign_in_subgroups"] = SIGN_IN_SUBGROUPS
    data["access_breakdown"] = access_breakdown
    data["access_subgroups"] = ACCESS_ISSUE_SUBGROUPS
    data["access_issue_count"] = access_issue_count
    # Legacy keys for in-flight HTML
    data["dev_priority_groups"] = PRIORITY_GROUPS
    data["dev_priority_summaries"] = priority_summaries
    data["issues"] = loop_issues
    loop_keys = set(loop_issues.keys())
    for query in data.get("queries") or []:
        keys = [k for k in query.get("issue_keys", []) if k in loop_keys]
        query["issue_keys"] = keys
        query["count"] = len(keys)
    if data.get("totals"):
        data["totals"]["unique_issues"] = len(loop_issues)
    data["derived_clients"] = derived_clients
    data["substantive_themes"] = loop_themes
    data["themes"] = loop_themes
    data["theme_categories"] = loop_themes
    data["assessed_issue_chart"] = build_assessed_issue_chart(loop_issues)
    data["assessed_category_order"] = ASSESSED_CATEGORY_ORDER
    data["resolution_buckets"] = build_resolution_buckets(loop_issues)
    data["weekly_trend"] = build_weekly_trend(loop_issues)
    data["client_open_closed"] = build_status_by_client(derived_clients, loop_issues)
    data["excluded_themes"] = sorted(EXCLUDED_THEMES | NON_LOOP_DASHBOARD_THEMES)
    data["problem_type_meta"] = PROBLEM_TYPE_META
    data["problem_type_order"] = PROBLEM_TYPE_ORDER
    data["jql_query_refs"] = build_jql_query_refs(data.get("queries") or [])
    data["executive_summary"] = build_loop_executive_summary(
        loop_themes, len(loop_issues), account_type_breakdown
    )
    data["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    data["recommendations"] = [
        rec for rec in data.get("recommendations", [])
        if not any(
            skip in rec.get("title", "").lower()
            for skip in ("tv /", "pillow", "icinga", "monitor", "hl7", "entertainment")
        )
    ]
    # Replace generic recommendations with priority-area actions
    if priority_summaries:
        data["recommendations"] = [
            {
                "title": f"{s['title']}: {s['count']:,} tickets ({s['pct']}%)",
                "detail": s["team_action"],
                "priority": "high" if s["priority"] == "high" else "medium" if s["priority"] == "medium" else "low",
            }
            for s in priority_summaries
            if s["id"] != "other"
        ][:4]
    return data


def _json_for_script(data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    return payload.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


CUSTOM_SECTION_HTML = """
  <section id="account-types">
    <div class="section-head"><h2>Account Types</h2><p>Patient vs client staff Loop accounts — click a card to view tickets</p></div>
    <div id="account-type-compare" class="account-type-compare"></div>
    <div class="panel"><h3>Patient vs Client Staff</h3><div class="chart-wrap"><canvas id="accountTypeChart"></canvas></div></div>
    <div class="account-type-grid" id="account-type-cards"></div>
    <div id="account-type-unclassified"></div>
  </section>
  <section id="issue-patterns">
    <div class="section-head"><h2>Issue Patterns</h2><p>Problem categories, access breakdown, and ticket history trends</p></div>
    <div class="panel" style="margin-bottom:1.25rem">
      <h3>Problem Categories</h3>
      <p style="font-size:.8rem;color:var(--muted);margin-bottom:.75rem">Common problem types across Loop tickets — click a bar to view tickets</p>
      <div id="assessed-issue-bars"></div>
    </div>
    <div id="access-breakdown-host"></div>
    <div class="grid-2" style="margin-top:1.25rem">
      <div class="panel"><h3>Resolution Time Distribution</h3><div class="chart-wrap tall"><canvas id="resolutionBucketChart"></canvas></div></div>
      <div class="panel"><h3>Weekly Ticket Volume</h3><div class="chart-wrap"><canvas id="weeklyTrendChart"></canvas></div></div>
      <div class="panel"><h3>Open vs Closed by Client (Top 12)</h3><div class="chart-wrap tall"><canvas id="clientStatusChart"></canvas></div></div>
    </div>
  </section>
"""

LOOP_NAV_HTML = """<nav>
  <a href="#overview" class="active">Overview</a>
  <a href="#query-summaries">Priorities</a>
  <a href="#account-types">Account Types</a>
  <a href="#issue-patterns">Issue Patterns</a>
  <a href="#clients">Clients</a>
  <a href="#queries">Query Explorer</a>
  <a href="#issues">Issue Explorer</a>
</nav>"""

QUERIES_SECTION_HTML = """
  <section id="queries">
    <div class="section-head"><h2>Query Explorer</h2><p>Select a Jira query to adjust dates, review stats, and view tickets</p></div>
    <div class="query-select-panel panel">
      <div class="query-select-row">
        <label for="query-select">Jira query</label>
        <select id="query-select" class="query-select"></select>
      </div>
      <div id="query-detail"></div>
    </div>
  </section>"""

OVERVIEW_KPI_BLOCK = """
    <div class="kpi-grid" id="kpi-grid"></div>"""

# Hidden placeholder so base renderAll() can still target assessed-issue-bars if needed
THEMES_SECTION_HTML = """
  <section id="themes" hidden aria-hidden="true">
    <div id="assessed-issue-bars-fallback"></div>
  </section>"""

CUSTOM_CSS = """
.qs-intro{padding:1rem 1.2rem;background:#f8fafc;border:2px solid var(--border);border-radius:12px;margin-bottom:1rem;font-size:.88rem;line-height:1.65;color:var(--slate)}
.qs-intro strong{color:var(--ink)}
.qs-problem-type{font-size:.72rem;color:var(--violet);font-weight:800;text-transform:uppercase;letter-spacing:.05em;margin-bottom:.25rem}
.qs-distinction{background:#fffbeb;border-left:4px solid var(--amber);padding:.65rem .9rem;margin:.75rem 0;border-radius:0 8px 8px 0;font-size:.84rem;line-height:1.55;color:var(--slate)}
.qs-distinction strong{color:var(--ink)}
.qs-examples{font-size:.84rem;color:var(--slate);margin:.65rem 0 .35rem;padding-left:1.1rem}
.qs-examples li{margin:.3rem 0}
.qs-subjects{font-size:.82rem;color:var(--muted);margin:.5rem 0}
.qs-jql-note{font-size:.78rem;color:var(--muted);margin-top:.55rem;padding:.5rem .65rem;background:#f1f5f9;border-radius:8px;line-height:1.45}
.qs-actions{margin-top:.75rem}
.dev-priority-grid,.priority-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:1rem;margin-top:1rem}
.dev-card,.priority-card{background:var(--card);border:2px solid var(--border);border-radius:14px;padding:1.1rem 1.2rem;box-shadow:var(--shadow);cursor:pointer;transition:transform .15s,box-shadow .15s;border-top:5px solid var(--indigo)}
.dev-card:hover,.priority-card:hover{transform:translateY(-2px);box-shadow:0 16px 40px rgba(79,70,229,.15)}
.dev-card.high,.priority-card.high{border-top-color:var(--rose)}.dev-card.medium,.priority-card.medium{border-top-color:var(--amber)}.dev-card.monitor,.priority-card.monitor{border-top-color:var(--muted);opacity:.92}
.dev-card-head,.priority-card-head{display:flex;justify-content:space-between;align-items:start;gap:.75rem;margin-bottom:.65rem}
.dev-card-head h4,.priority-card-head h4{font-size:.95rem;color:var(--ink);font-weight:800;line-height:1.3;flex:1}
.dev-badge,.priority-badge{font-size:.65rem;font-weight:800;text-transform:uppercase;letter-spacing:.05em;padding:.25rem .55rem;border-radius:6px;white-space:nowrap}
.dev-badge.high,.priority-badge.high{background:#ffe4e6;color:#be123c}.dev-badge.medium,.priority-badge.medium{background:#fef3c7;color:#b45309}.dev-badge.monitor,.priority-badge.monitor{background:#e2e8f0;color:#64748b}
.dev-stat,.priority-stat{font-family:"JetBrains Mono",monospace;font-size:1.6rem;font-weight:800;color:var(--ink);line-height:1}
.dev-stat-sub,.priority-stat-sub{font-size:.78rem;color:var(--muted);margin:.2rem 0 .65rem}
.dev-action,.priority-action{font-size:.84rem;color:var(--slate);line-height:1.55;margin:.65rem 0;padding:.65rem .75rem;background:#f0f9ff;border-radius:8px;border-left:3px solid var(--cyan)}
.dev-action strong,.priority-action strong{color:var(--ink);display:block;font-size:.72rem;text-transform:uppercase;letter-spacing:.04em;margin-bottom:.25rem}
.dev-examples,.priority-examples{font-size:.8rem;color:var(--muted);margin-top:.5rem}
.dev-examples li,.priority-examples li{margin:.25rem 0}
.sign-in-drilldown{margin-top:1.5rem;border:2px solid var(--violet);border-radius:14px;padding:1.25rem 1.35rem;background:linear-gradient(180deg,#faf5ff,#fff)}
.sign-in-drilldown h3{font-size:1rem;color:var(--ink);margin-bottom:.35rem;font-weight:800}
.sign-in-drilldown .lead{font-size:.88rem;color:var(--muted);margin-bottom:1rem;line-height:1.55}
.sub-breakdown-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:.85rem;margin-top:.75rem}
.sub-card{background:#fff;border:1px solid var(--border);border-radius:12px;padding:1rem;cursor:pointer;transition:box-shadow .15s;border-left:4px solid var(--indigo)}
.sub-card:hover{box-shadow:0 8px 24px rgba(79,70,229,.12)}
.sub-card.top{border-left-color:var(--rose)}
.sub-card-stat{font-family:"JetBrains Mono",monospace;font-size:1.35rem;font-weight:800;color:var(--ink)}
.sub-card-pct{font-size:.75rem;color:var(--muted);margin-bottom:.5rem}
.sub-card p{font-size:.82rem;color:var(--slate);line-height:1.5;margin:.45rem 0}
.sub-card-action{font-size:.78rem;color:var(--slate);background:#f8fafc;padding:.55rem .65rem;border-radius:8px;margin-top:.55rem;line-height:1.45}
.sub-card-subjects{font-size:.72rem;color:var(--muted);margin-top:.4rem}
.account-type-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:1rem;margin-top:1rem}
.account-type-card{background:var(--card);border:2px solid var(--border);border-radius:14px;padding:1.1rem 1.2rem;box-shadow:var(--shadow);cursor:pointer;transition:transform .15s,box-shadow .15s;border-top:5px solid var(--indigo)}
.account-type-card:hover{transform:translateY(-2px);box-shadow:0 16px 40px rgba(79,70,229,.15)}
.account-type-card.patient{border-top-color:var(--indigo)}.account-type-card.client_staff{border-top-color:var(--cyan)}.account-type-card.other{border-top-color:var(--muted)}
.account-type-stat{font-family:"JetBrains Mono",monospace;font-size:1.75rem;font-weight:800;color:var(--ink);line-height:1}
.account-type-stat-sub{font-size:.78rem;color:var(--muted);margin:.25rem 0 .65rem}
.account-type-themes{font-size:.8rem;color:var(--slate);margin-top:.55rem;line-height:1.55}
.account-type-themes li{margin:.2rem 0}
.account-type-compare{background:#f8fafc;border:2px solid var(--border);border-radius:12px;padding:1rem 1.15rem;margin-bottom:1rem;font-size:.88rem;line-height:1.65;color:var(--slate)}
.account-type-compare strong{color:var(--ink)}
.account-type-unclassified{margin-top:1rem;padding:.85rem 1rem;background:#f8fafc;border:1px dashed var(--border);border-radius:10px;font-size:.84rem;color:var(--muted);cursor:pointer;line-height:1.55}
.account-type-unclassified:hover{background:#eef2ff;color:var(--slate)}
.account-type-unclassified strong{color:var(--ink)}
#products,#insights,#themes,#operations,#recommendations,#kpis,#query-metrics{display:none!important}
nav a[href="#products"],nav a[href="#insights"],nav a[href="#themes"],nav a[href="#operations"],nav a[href="#recommendations"],nav a[href="#kpis"]{display:none!important}
.issue-table.loop-only th:nth-child(3),.issue-table.loop-only td:nth-child(3){display:none}
.query-select-panel{padding:1.25rem}
.query-select-row{display:flex;flex-direction:column;gap:.35rem;margin-bottom:1rem}
.query-select-row label{font-size:.72rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:700}
.query-select{width:100%;max-width:640px;padding:.6rem .75rem;border:2px solid var(--border);border-radius:10px;font-family:inherit;font-size:.88rem;font-weight:600;color:var(--ink);background:#fff;cursor:pointer}
.query-select:focus{outline:none;border-color:var(--violet);box-shadow:0 0 0 3px rgba(124,58,237,.15)}
.query-detail-card{background:#f8fafc;border:2px solid var(--border);border-radius:12px;padding:1.1rem 1.2rem}
.query-detail-head{display:flex;justify-content:space-between;align-items:start;gap:1rem;margin-bottom:1rem;flex-wrap:wrap}
.query-detail-head h4{font-size:1rem;color:var(--ink);font-weight:800;flex:1;line-height:1.35}
.query-enable-row{display:flex;align-items:center;gap:.5rem;font-size:.84rem;color:var(--slate);font-weight:600}
.query-enable-row input{width:18px;height:18px;cursor:pointer}
"""

CUSTOM_JS = r"""/* LOOP_LEGACY_DASHBOARD */
function isLoopLegacyDashboard(){ return DATA.dashboard_customization === 'loop_legacy'; }

function isLoopDashboardTheme(theme){
  const allowed = new Set(DATA.loop_dashboard_themes || []);
  return allowed.has(theme || 'Other Reported Issue');
}

function filterLoopDashboardIssues(issues){
  if(!isLoopLegacyDashboard()) return issues;
  return issues.filter(i=>{
    const product = (i.product||'').trim();
    if(product && product !== (DATA.loop_product || 'Loop')) return false;
    return isLoopDashboardTheme(i.theme);
  });
}

function applyLoopDashboardChrome(){
  if(!isLoopLegacyDashboard()) return;
  document.querySelector('.issue-table')?.classList.add('loop-only');
  const headerRow = document.querySelector('.issue-table thead tr');
  if(headerRow && !headerRow.dataset.loopPatched){
    const headers = [...headerRow.querySelectorAll('th')];
    const productIdx = headers.findIndex(th=>th.textContent.trim()==='Product');
    if(productIdx>=0) headers[productIdx].remove();
    headerRow.dataset.loopPatched='1';
  }
  const search = document.getElementById('issue-search');
  if(search) search.placeholder = 'Search key, summary, assignee, status, theme...';
}

function removeLoopHiddenSections(){
  if(!isLoopLegacyDashboard()) return;
  document.getElementById('products')?.remove();
  document.querySelector('nav a[href="#products"]')?.remove();
  document.getElementById('theme-bars')?.remove();
  document.getElementById('query-grid')?.remove();
}

function applyLoopOverviewChrome(){
  if(!isLoopLegacyDashboard()) return;
  const head = document.querySelector('#overview .section-head h2');
  if(head) head.textContent = 'Overview';
  const sub = document.querySelector('#overview .section-head p');
  if(sub) sub.textContent = 'Executive summary and portfolio health metrics — click any KPI to drill down';
  const clientsHead = document.querySelector('#clients .section-head h2');
  if(clientsHead) clientsHead.textContent = 'Clients';
  const clientsSub = document.querySelector('#clients .section-head p');
  if(clientsSub) clientsSub.textContent = 'Volume and open rate by client — derived from ticket summary facility codes';
}

const _makeChartOriginal = makeChart;
makeChart = function(id,type,labels,data,opts={}){
  if(!document.getElementById(id)) return;
  return _makeChartOriginal(id,type,labels,data,opts);
};

const _renderIssueTableOriginal = renderIssueTable;
renderIssueTable = function(issues){
  if(!isLoopLegacyDashboard()) return _renderIssueTableOriginal(issues);
  const tbody=document.getElementById('issue-rows');
  tbody.innerHTML=issues.slice(0,500).map(i=>{
    const timing=i.is_open?(i.age_days?i.age_days+'d open':'Open'):(i.resolution_hours!=null?fmtHours(i.resolution_hours):'—');
    return `<tr data-key="${esc(i.key)}"><td><strong>${esc(i.key)}</strong></td><td>${esc(i.summary)}</td><td>${esc(i.status)}</td><td>${priorityBadge(i.priority)}</td><td>${esc((i.created||'').slice(0,10))}</td><td>${esc(String(timing))}</td><td>${esc(i.assignee||'—')}</td></tr>`;
  }).join('');
  if(issues.length>500) tbody.innerHTML+='<tr><td colspan="7" style="color:var(--muted);font-style:italic">Showing first 500 of '+issues.length+'</td></tr>';
  tbody.querySelectorAll('tr[data-key]').forEach(tr=>tr.addEventListener('click',()=>openIssue(tr.dataset.key)));
};

const _openIssueOriginal = openIssue;
openIssue = function(key){
  if(!isLoopLegacyDashboard()) return _openIssueOriginal(key);
  const i=DATA.issues[key]; if(!i)return;
  document.getElementById('modal-title').textContent=i.key+': '+i.summary;
  const age=i.is_open?(i.age_days?i.age_days+' days open':'Open'):'';
  const res=i.resolution_hours!=null?fmtHours(i.resolution_hours):'';
  document.getElementById('modal-body').innerHTML=`
    <dl class="detail-grid">
      <dt>Status</dt><dd>${esc(i.status)}</dd>
      <dt>Priority</dt><dd>${priorityBadge(i.priority)}</dd>
      <dt>Resolution</dt><dd>${esc(i.resolution||'—')}</dd>
      <dt>Assignee</dt><dd>${esc(i.assignee||'—')}</dd>
      <dt>Reporter</dt><dd>${esc(i.reporter||'—')}</dd>
      <dt>Created</dt><dd>${esc(i.created)}</dd>
      <dt>Resolved</dt><dd>${esc(i.resolved||'—')}</dd>
      <dt>Timing</dt><dd>${esc(age||res||'—')}</dd>
      <dt>Issue type</dt><dd>${esc(i.theme||'—')}</dd>
      <dt>Account type</dt><dd>${esc((DATA.account_type_labels||{})[i.account_type||classifyLoopAccountType(i)]||i.account_type||'—')}</dd>
      <dt>Reported problem</dt><dd>${esc(i.assessed_issue||'—')}</dd>
      ${i.theme_evidence&&i.theme_evidence.length?'<dt>Evidence</dt><dd>'+esc(i.theme_evidence.join(', '))+'</dd>':''}
      <dt>Labels</dt><dd>${esc(i.labels||'—')}</dd>
    </dl>
    <div class="detail-block"><h4>Description</h4>${esc(i.description)||'<em>No description</em>'}</div>
    ${i.comments_preview?'<div class="detail-block"><h4>Comments ('+esc(i.comment_count)+')</h4>'+esc(i.comments_preview)+'</div>':''}`;
  document.getElementById('modal').classList.add('open');
};

function loopLegacyClients(clients){
  if(!isLoopLegacyDashboard() || !DATA.derived_clients?.length) return clients;
  return DATA.derived_clients;
}

function parseClientName(name){
  const m = (name||'').trim().match(/^(.+?)\\s*\\(([A-Z0-9-]+)\\)\\s*$/);
  return m ? {name:m[1].trim(), code:m[2]} : {name:(name||'').trim(), code:''};
}

function extractAccountCodeFromJql(jql, title){
  const entries = [];
  const re = /"([A-Z0-9-]+)\\s*\\[([A-Z0-9/-]+)\\]:\\s*([^"]*)"/g;
  let m;
  while((m = re.exec(jql||''))){
    const bc = m[2].trim();
    if(bc.toUpperCase() !== 'N/A') entries.push([bc, m[3].trim()]);
  }
  if(!entries.length) return '';
  const codes = {};
  entries.forEach(([bc])=>{ codes[bc] = (codes[bc]||0) + 1; });
  const keys = Object.keys(codes);
  if(keys.length === 1) return keys[0];
  if(title){
    const words = title.toLowerCase().replace(/[^\\w\\s]/g,' ').split(/\\s+/).filter(w=>w.length>2);
    let bestCode = '', bestScore = 0;
    entries.forEach(([bc, desc])=>{
      const descL = desc.toLowerCase();
      const score = words.reduce((n,w)=>n+(descL.includes(w)?1:0),0);
      if(score > bestScore){ bestScore = score; bestCode = bc; }
    });
    if(bestCode) return bestCode;
  }
  return keys.sort((a,b)=>codes[b]-codes[a])[0];
}

function extractAccountCodeFromTitle(name){
  const text = (name||'').trim();
  const pm = text.match(/\\(([^)]+)\\)\\s*$/);
  if(pm){
    const inner = pm[1].trim();
    if(/^[A-Z0-9-]+$/.test(inner)) return inner;
    const parts = inner.split(/,\\s*/).map(s=>s.trim()).filter(Boolean);
    for(const part of parts){
      if(/^[A-Z0-9-]+$/.test(part)) return part;
    }
  }
  const tm = text.match(/[-–]\\s*([A-Z0-9-]+)\\s*$/);
  return tm ? tm[1] : '';
}

function resolveClientAccountCode(name, jql){
  const text = (name||'').trim();
  let accountName = text.replace(/\\([^)]*\\)\\s*$/, '').trim();
  accountName = accountName.replace(/[-–]\\s*[A-Z0-9-]+\\s*$/, '').trim() || text;
  const single = text.match(/^(.+?)\\s*\\(([A-Z0-9-]+)\\)\\s*$/);
  if(single) return {name:single[1].trim(), code:single[2]};

  const jqlCode = extractAccountCodeFromJql(jql, text);
  if(jqlCode){
    const codes = {};
    const re = /"([A-Z0-9-]+)\\s*\\[([A-Z0-9/-]+)\\]:\\s*([^"]*)"/g;
    let m;
    while((m = re.exec(jql||''))){
      const bc = m[2].trim();
      if(bc.toUpperCase() !== 'N/A') codes[bc] = (codes[bc]||0) + 1;
    }
    if(Object.keys(codes).length === 1) return {name:accountName, code:jqlCode};
  }

  const pm = text.match(/\\(([^)]+)\\)\\s*$/);
  if(pm && pm[1].includes(',')){
    for(const part of pm[1].split(/,\\s*/)){
      const p = part.trim();
      if(/^[A-Z0-9-]+$/.test(p)) return {name:accountName, code:p};
    }
  }

  if(jqlCode) return {name:accountName, code:jqlCode};

  const titleCode = extractAccountCodeFromTitle(text);
  return {name:accountName, code:titleCode||''};
}

function clientChartLabel(c, maxLen=28){
  const code = c.code || resolveClientAccountCode(c.name||'', c.jql||'').code;
  const accountName = c.client_name || parseClientName(c.name||'').name;
  if(!code) return (accountName||'Unknown').substring(0, maxLen);
  if(!accountName) return code;
  const suffix = ' ('+code+')';
  const budget = maxLen - suffix.length;
  if(budget <= 0) return code;
  if(accountName.length <= budget) return accountName + suffix;
  return accountName.substring(0, budget - 1).trim() + '…' + suffix;
}

function clientOpenRateLabel(c){
  const code = c.code || resolveClientAccountCode(c.name||'', c.jql||'').code;
  return code || c.id || 'Unknown';
}

function clientTableCell(c){
  const code = c.code || parseClientName(c.name||'').code;
  const accountName = c.client_name || parseClientName(c.name||'').name;
  if(code && accountName){
    return `<strong>${esc(accountName)}</strong> <span style="color:var(--muted)">(${esc(code)})</span>`;
  }
  return `<strong>${esc(c.name||code||'Unknown')}</strong>`;
}

function loopLegacyThemes(issues){
  const summaries = DATA.priority_summaries || DATA.dev_priority_summaries || [];
  if(isLoopLegacyDashboard() && summaries.length){
    return summaries
      .filter(s=>s.id!=='other' || s.count>0)
      .map(s=>({
        name:s.title,count:s.count,pct:s.pct,issue_keys:s.issue_keys,
        examples:s.examples||[],priority:s.priority,
      }));
  }
  if(isLoopLegacyDashboard() && DATA.substantive_themes?.length){
    return DATA.substantive_themes;
  }
  const excluded = new Set(DATA.excluded_themes || ['Support Tier 1','General Support']);
  return computeThemes(issues).filter(t=>!excluded.has(t.name));
}

function classifySignInSubgroup(issue){
  const strip = s=>(s||'').replace(/^[A-Z0-9-]+:\s*/i,'').trim();
  const summary = strip(issue.summary).toLowerCase();
  const text = [summary, (issue.assessed_issue||'').substring(0,300),
    (issue.comments_preview||'').substring(0,1500), (issue.description||'').substring(0,500)].join(' ').toLowerCase();
  if(/unable to (?:log|sign)|not able to (?:log|sign)|cannot log|can.?t log|login failed|won.?t log|will not log|locked out|account locked|lockout|lock.?out|too many.{0,25}(failed )?login|account is locked|were locked|was locked|unlocked (?:the )?(?:user|account|patient)|locked (?:them|acct|themselves?)/.test(text)) return 'login_fails';
  if(/username\s*\/?\s*password|username and password|credentials|loop id|don.?t know.{0,20}(password|credentials|username)/.test(text)) return 'missing_credentials';
  if(/access to loop|loop access|loop account access|unable to access loop/.test(text)) return 'access_request';
  return 'other_sign_in';
}

function computeSignInBreakdown(issues){
  const signInIssues = issues.filter(i=>['Login / Access Failure','Credentials / Username Request'].includes(i.theme));
  const meta = {};
  (DATA.sign_in_subgroups||[]).forEach(s=>{ meta[s.id]=s; });
  const buckets = {};
  ['access_request','login_fails','missing_credentials','other_sign_in'].forEach(id=>{
    buckets[id]={issue_keys:[],examples:{},subjects:{}};
  });
  signInIssues.forEach(i=>{
    const id = classifySignInSubgroup(i);
    const b = buckets[id] || buckets.other_sign_in;
    b.issue_keys.push(i.key);
    const ex = (i.assessed_issue||'').trim();
    if(ex) b.examples[ex]=(b.examples[ex]||0)+1;
    const sub = (i.summary||'').replace(/^[A-Z0-9-]+:\s*/i,'').trim();
    if(sub) b.subjects[sub]=(b.subjects[sub]||0)+1;
  });
  const total = signInIssues.length || 1;
  return ['access_request','login_fails','missing_credentials','other_sign_in'].map(id=>{
    const b = buckets[id];
    const count = b.issue_keys.length;
    if(!count) return null;
    const m = meta[id] || {};
    return {
      id, title:m.title||id, description:m.description||'', team_action:m.team_action||'',
      count, pct_of_sign_in:Math.round(100*count/total*10)/10,
      issue_keys:b.issue_keys,
      top_subjects:Object.entries(b.subjects).sort((a,b)=>b[1]-a[1]).slice(0,3).map(([t,c])=>t+' ('+c+'×)'),
    };
  }).filter(Boolean);
}

function computePrioritySummaries(issues){
  const groups = DATA.priority_groups || DATA.dev_priority_groups || [];
  const total = issues.length || 1;
  const buckets = {};
  groups.forEach(g=>{ buckets[g.id]={...g,count:0,open_count:0,issue_keys:[],examples:{},subjects:{}}; });
  issues.forEach(i=>{
    let groupId = 'other';
    for(const g of groups){
      if((g.themes||[]).includes(i.theme||'')){ groupId = g.id; break; }
    }
    const b = buckets[groupId];
    if(!b) return;
    b.count++; b.issue_keys.push(i.key);
    if(isOpen(i)) b.open_count++;
    const ex = (i.assessed_issue||'').trim();
    if(ex) b.examples[ex]=(b.examples[ex]||0)+1;
    const s = (i.summary||'').trim();
    if(s) b.subjects[s]=(b.subjects[s]||0)+1;
  });
  return groups.map(g=>{
    const b = buckets[g.id];
    if(!b || !b.count) return null;
    return {
      id:g.id, title:g.title, priority:g.priority,
      description:g.description, team_action:g.team_action||g.dev_action||'',
      count:b.count, pct:Math.round(100*b.count/total*10)/10,
      open_count:b.open_count, issue_keys:b.issue_keys,
      examples:Object.entries(b.examples).sort((a,b)=>b[1]-a[1]).slice(0,3).map(([t])=>t),
      breakdown: g.id==='sign_in' ? computeSignInBreakdown(issues) : undefined,
    };
  }).filter(Boolean);
}

function renderSignInBreakdown(breakdown, signInTotal){
  if(!breakdown || !breakdown.length) return '';
  const top3 = breakdown.filter(b=>b.id!=='other_sign_in').slice(0,3);
  const cards = breakdown.map((b,i)=>`
    <div class="sub-card ${i===0?'top':''}" data-keys='${JSON.stringify(b.issue_keys)}' data-title="${esc(b.title)}">
      <div class="sub-card-stat">${b.count.toLocaleString()}</div>
      <div class="sub-card-pct">${b.pct_of_sign_in}% of sign-in tickets (${signInTotal.toLocaleString()} total)</div>
      <strong style="font-size:.88rem;color:var(--ink)">${esc(b.title)}</strong>
      <p>${esc(b.description)}</p>
      <div class="sub-card-action"><strong>Suggested next step</strong>${esc(b.team_action)}</div>
      ${b.top_subjects&&b.top_subjects.length?`<div class="sub-card-subjects">Common subjects: ${b.top_subjects.map(x=>esc(x)).join('; ')}</div>`:''}
    </div>`).join('');
  return `<div class="sign-in-drilldown">
    <h3>Sign-in & Access — actionable breakdown</h3>
    <p class="lead">${signInTotal.toLocaleString()} tickets (${Math.round(100*signInTotal/(filterLoopDashboardIssues(activeIssues()).length||1))}% of all Loop tickets) fall in this category. These are the specific problems users report — each suggests a different product fix.</p>
    <div class="chart-wrap" style="height:220px;margin-bottom:1rem"><canvas id="signInBreakdownChart"></canvas></div>
    <div class="sub-breakdown-grid">${cards}</div>
  </div>`;
}

function generalizeHighImpactLabel(text, theme){
  const s = (text||'').replace(/\s+/g,' ').trim();
  if(!s) return theme==='Login / Access Failure'||theme==='Credentials / Username Request' ? 'Access issues' : 'Other issue';
  const lower = s.toLowerCase();
  if(/(?:did not|didn't|not|never)\s+(?:send|receive|get|arrive).*(?:password|reset).*(?:email|link)|forgot password option did not send|password reset email not/.test(lower)) return "Didn't receive password";
  if(/(?:did not|didn't|not|never)\s+(?:send|receive|get|arrive).*(?:activation|activate).*(?:email|link)/.test(lower)) return "Didn't receive activation email";
  if(/\bforgot password\b/.test(lower)) return 'Forgot password';
  if(/\bpassword reset\b|\breset password\b/.test(lower)) return 'Password reset';
  if(/\bactivation\b|\bactivate\b|\bactivating\b|new loop account|provisioning/.test(lower)) return 'Activation';
  if(/\baccess to loop\b|\bcannot log|\bcan.?t log|\bunable to log|\bnot able to log|\bunable to sign|\bnot able to sign|\blocked out\b|\busername\s*\/?\s*password\b|\bcredentials\b|\bloop access\b|\bloop id\b/.test(lower)) return 'Access issues';
  const fallbacks = {'Login / Access Failure':'Access issues','Credentials / Username Request':'Access issues','Password Reset':'Password reset','Account Activation':'Activation','New Account / Provisioning':'Activation','App / Software':'Access issues'};
  return fallbacks[theme] || 'Other issue';
}

function classifyAccessSubgroup(issue){
  const strip = s=>(s||'').replace(/^[A-Z0-9-]+:\s*/i,'').trim();
  const summary = strip(issue.summary);
  const text = [issue.summary||'', (issue.assessed_issue||'').substring(0,300), (issue.comments_preview||'').substring(0,1500), (issue.description||'').substring(0,500)].join(' ').toLowerCase();
  if(/staff (?:account|loop|login|access|user|member|permissions?)|loop staff|clinical staff|\/admin\/practices\/\d+\/accounts\/|Staff Loop|Staff Account|provider.{0,20}loop|physician.{0,20}loop|doctor.{0,20}(?:loop|access)|practice #\d+|smart app|Hello Inbox:.*Staff/i.test(text) || /staff|provider|physician|doctor|smart app|clinical/i.test(summary)) return 'staff_provider_access';
  if(/locked out|account locked|lockout|lock.?out|too many.{0,25}(failed )?login|account is locked|were locked|was locked|unlocked (?:the )?(?:user|account|patient)/.test(text)) return 'account_locked_out';
  if(/patient (?:called|is calling|calling).*(?:access|help|assist)|called patient.*(?:access|log|sign)|patient is needing assistance/.test(text)) return 'patient_phone_support';
  if(/username\s*\/?\s*password|username and password|credentials|loop id|don.?t know.{0,20}(password|credentials|username)|help with username/.test(text)) return 'missing_credentials';
  if(/unable to (?:log|sign)|not able to (?:log|sign)|cannot log|can.?t log|they cannot login|unable to login|can not log into/.test(text)) return 'login_fails';
  if(/^(?:Access to Loop|Loop Access|Loop account access|loop account access|access to loop account|Loop Account Access)\.?$/i.test(summary.trim()) || (/access to loop|loop access|loop account access|unable to access loop/.test(text) && !/unable to (?:log|sign)|not able to (?:log|sign)|username/.test(text))) return 'vague_access_request';
  return 'other_access';
}

function computeAccessBreakdown(issues){
  const stripSitePrefix = s => (s||'').replace(/^[A-Z0-9-]+:\s*/i,'').trim();
  const accessIssues = issues.filter(i=>{
    const t = (i.assessed_issue||'').trim();
    return t.length >= 8 && generalizeHighImpactLabel(t, i.theme||'') === 'Access issues';
  });
  const meta = {};
  (DATA.access_subgroups||[]).forEach(s=>{ meta[s.id]=s; });
  const order = ['missing_credentials','login_fails','vague_access_request','patient_phone_support','staff_provider_access','account_locked_out','other_access'];
  const buckets = {};
  order.forEach(id=>{ buckets[id]={issue_keys:[],subjects:{}}; });
  accessIssues.forEach(i=>{
    const id = classifyAccessSubgroup(i);
    const b = buckets[id] || buckets.other_access;
    b.issue_keys.push(i.key);
    const sub = stripSitePrefix(i.summary);
    if(sub) b.subjects[sub]=(b.subjects[sub]||0)+1;
  });
  const total = accessIssues.length || 1;
  return order.map(id=>{
    const b = buckets[id];
    const count = b.issue_keys.length;
    if(!count) return null;
    const m = meta[id] || {};
    return {
      id, title:m.title||id, description:m.description||'', team_action:m.team_action||'',
      count, pct_of_access:Math.round(100*count/total*10)/10,
      issue_keys:b.issue_keys,
      top_subjects:Object.entries(b.subjects).sort((a,b)=>b[1]-a[1]).slice(0,3).map(([t,c])=>t+' ('+c+'×)'),
    };
  }).filter(Boolean);
}

function renderAccessBreakdownSection(issues){
  const host = document.getElementById('access-breakdown-host');
  if(!host) return;
  const breakdown = computeAccessBreakdown(issues);
  const accessTotal = breakdown.reduce((n,b)=>n+b.count,0) || DATA.access_issue_count || 0;
  if(!breakdown.length){
    host.innerHTML = '';
    return;
  }
  const primary = breakdown.filter(b=>b.id!=='other_access');
  const cards = breakdown.map((b,i)=>`
    <div class="sub-card ${i===0?'top':''}" data-keys='${JSON.stringify(b.issue_keys)}' data-title="${esc(b.title)}">
      <div class="sub-card-stat">${b.count.toLocaleString()}</div>
      <div class="sub-card-pct">${b.pct_of_access}% of access issues (${accessTotal.toLocaleString()} total)</div>
      <strong style="font-size:.88rem;color:var(--ink)">${esc(b.title)}</strong>
      <p>${esc(b.description)}</p>
      <div class="sub-card-action"><strong>Suggested next step</strong>${esc(b.team_action)}</div>
      ${b.top_subjects&&b.top_subjects.length?`<div class="sub-card-subjects">Common subjects: ${b.top_subjects.map(x=>esc(x)).join('; ')}</div>`:''}
    </div>`).join('');
  host.innerHTML = `<div class="sign-in-drilldown" style="margin-top:1.5rem">
    <h3>Access Issues — actionable breakdown</h3>
    <p class="lead">${accessTotal.toLocaleString()} tickets are classified as <strong>Access issues</strong>. These sub-themes show the specific problems within that category — each suggests a different fix.</p>
    <div class="chart-wrap" style="height:${Math.max(220, primary.length*36+40)}px;margin-bottom:1rem"><canvas id="accessBreakdownChart"></canvas></div>
    <div class="sub-breakdown-grid">${cards}</div>
  </div>`;
  host.querySelectorAll('.sub-card').forEach(card=>{
    card.addEventListener('click',()=>showIssues(JSON.parse(card.dataset.keys), card.dataset.title));
  });
  if(primary.length){
    makeChart('accessBreakdownChart','bar',
      primary.map(b=>b.title.length>32?b.title.substring(0,32)+'…':b.title),
      primary.map(b=>b.count),
      {bg:['#6366f1','#4f46e5','#0891b2','#06b6d4','#f59e0b','#f43f5e','#94a3b8'].slice(0,primary.length),
       options:{indexAxis:'y',plugins:{legend:{display:false}},scales:{x:{beginAtZero:true,grid:{color:'#e0e7ff'}},y:{grid:{display:false},ticks:{font:{size:10}}}}}});
  }
}

const _renderQuerySummariesOriginal = renderQuerySummaries;
renderQuerySummaries = function(queries){
  if(!isLoopLegacyDashboard()){
    return _renderQuerySummariesOriginal(queries);
  }
  const host = document.getElementById('query-summary-list');
  const issues = filterLoopDashboardIssues(activeIssues());
  const summaries = computePrioritySummaries(issues);
  const primary = summaries.filter(s=>s.id!=='other');
  const other = summaries.find(s=>s.id==='other');
  const signIn = summaries.find(s=>s.id==='sign_in');
  if(!summaries.length){
    host.innerHTML = '<p class="qs-empty">No tickets match the current date filters.</p>';
    return;
  }
  const intro = `<div class="qs-intro"><strong>Where to focus effort.</strong> Tickets are grouped into a small set of widespread Loop problems. Start with the highest-volume areas — click any card to view the underlying tickets.</div>`;
  const chartBlock = `<div class="panel" style="margin-bottom:1.25rem"><h3>Ticket volume by priority area</h3><div class="chart-wrap"><canvas id="priorityAreaChart"></canvas></div></div>`;
  const cards = primary.map(s=>`
    <div class="priority-card ${s.priority}" data-keys='${JSON.stringify(s.issue_keys)}' data-title="${esc(s.title)}">
      <div class="priority-card-head">
        <h4>${esc(s.title)}</h4>
        <span class="priority-badge ${s.priority}">${s.priority==='high'?'High impact':s.priority==='medium'?'Moderate':'Monitor'}</span>
      </div>
      <div class="priority-stat">${s.count.toLocaleString()}</div>
      <div class="priority-stat-sub">${s.pct}% of Loop tickets · ${s.open_count} open</div>
      <p style="font-size:.86rem;color:var(--slate);line-height:1.55">${esc(s.description)}</p>
      <div class="priority-action"><strong>Suggested next step</strong>${esc(s.id==='sign_in' ? 'See Issue Patterns for the access breakdown by sub-theme.' : s.team_action)}</div>
      ${s.id!=='sign_in'&&s.examples&&s.examples.length?`<ul class="priority-examples">${s.examples.map(e=>'<li>'+esc(e.length>100?e.substring(0,100)+'…':e)+'</li>').join('')}</ul>`:''}
    </div>`).join('');
  const otherBlock = other ? `
    <details class="query-summary" style="margin-top:1rem" data-keys='${JSON.stringify(other.issue_keys)}' data-title="${esc(other.title)}">
      <summary><span class="qs-title">${esc(other.title)}</span><span class="qs-meta">${other.count.toLocaleString()} tickets · ${other.pct}%</span></summary>
      <div class="qs-body"><p>${esc(other.description)}</p><p style="font-size:.84rem;color:var(--muted)">${esc(other.team_action)}</p>
      <div class="qs-actions"><button type="button" class="btn btn-ghost btn-sm qs-view-tickets">View tickets</button></div></div>
    </details>` : '';
  host.innerHTML = intro + chartBlock + `<div class="priority-grid">${cards}</div>` + otherBlock;
  host.querySelectorAll('.priority-card').forEach(card=>{
    card.addEventListener('click',()=>showIssues(JSON.parse(card.dataset.keys),card.dataset.title));
  });
  host.querySelectorAll('.qs-view-tickets').forEach(btn=>{
    btn.addEventListener('click',e=>{
      e.preventDefault(); e.stopPropagation();
      const el = btn.closest('[data-keys]');
      showIssues(JSON.parse(el.dataset.keys), el.dataset.title);
    });
  });
  if(primary.length){
    makeChart('priorityAreaChart','bar', primary.map(s=>s.title.replace(' Failures','').replace(' & Onboarding','')),
      primary.map(s=>s.count),
      {bg:primary.map(s=>s.priority==='high'?'#f43f5e':s.priority==='medium'?'#f59e0b':'#94a3b8'),
       options:{indexAxis:'y',plugins:{legend:{display:false}},scales:{x:{beginAtZero:true,grid:{color:'#e0e7ff'}},y:{grid:{display:false}}}}
      });
  }
  const qsHead = document.querySelector('#query-summaries .section-head h2');
  if(qsHead) qsHead.textContent = 'Priorities';
  const qsSub = document.querySelector('#query-summaries .section-head p');
  if(qsSub) qsSub.textContent = 'Widespread Loop problems ranked by volume — click to view tickets';
  const navLink = document.querySelector('nav a[href="#query-summaries"]');
  if(navLink) navLink.textContent = 'Priorities';
};

function classifyLoopAccountType(issue){
  const strip = s=>(s||'').replace(/^[A-Z0-9-]+:\s*/i,'').trim();
  const summary = issue.summary || '';
  const stripped = strip(summary);
  const text = [summary, issue.description||'', issue.comments_preview||''].join(' ');
  const staff = /staff (?:account|loop|login|access|user|member|permissions?)|loop staff|clinical staff|staff issue|\/admin\/practices\/\d+\/accounts\/|Staff Loop|Staff Account|Staff issue|provider.{0,20}loop|physician.{0,20}loop|doctor.{0,20}(?:loop|access)|add new user|new user request|practice #\d+|smart app|care team|permissions.{0,30}loop|CCMA|nurse.{0,20}loop|enrolling patient|reach patients?.{0,20}loop|Hello Inbox:.*Staff/i.test(text)
    || /staff|provider|physician|doctor|new user|permissions|smart app|enrollment|care plan|remove.{0,15}provider|add.{0,15}physician|clinical/i.test(stripped);
  const patient = /patient (?:account|is|was|called|states?|needs|wants|trying|portal)|patients loop|called patient|reached the patient|verified the patient|patient.{0,25}(?:log(?:ging)?|sign(?:ing)?|activat|password|access)|\/admin\/app_users\/|Loop ID:\s*\d+|opt(?:ing)? out.{0,20}loop|close.{0,15}loop account|mychart|patient portal/i.test(text)
    || /^(?:Loop Account Access|Loop Account Activation|Access to Loop|Username\/password|Forgot password|Unable to access [Ll]oop|Unable to sign into loop|Not able to (?:log|sign) into [Ll]oop|Unable to login to loop|Can not log into Loop|No Loop account|Unable to activate account|Loop Inquiry|Wrong Number|Trying to reach doctors office)/i.test(stripped);
  if(staff && !patient) return 'client_staff';
  if(patient && !staff) return 'patient';
  if(staff && patient){
    if(/staff|provider|physician|doctor|new user|permissions|smart app|enrollment|care plan|clinical/i.test(stripped)) return 'client_staff';
    if(/^(?:Loop Account Access|Loop Account Activation|Access to Loop|Username\/password|Forgot password|Unable to access|Not able to|Unable to login|Can not log into Loop|No Loop account|Unable to activate|Loop Inquiry|Wrong Number|Trying to reach doctors office)/i.test(stripped)) return 'patient';
    return /\/admin\/practices\/\d+\/accounts\/|staff (?:account|loop|login|access)/i.test(text) ? 'client_staff' : 'patient';
  }
  if(/log(?:ging)?|sign(?:ing)?|access|password|activat|username/i.test(stripped)) return 'patient';
  return 'other';
}

function ensureIssueAccountTypes(issues){
  issues.forEach(i=>{ if(!i.account_type) i.account_type = classifyLoopAccountType(i); });
}

function problemLabelForIssue(issue){
  const assessed = (issue.assessed_issue||'').trim();
  const theme = issue.theme || 'Other Reported Issue';
  if(assessed.length >= 8) return generalizeHighImpactLabel(assessed, theme);
  const map = {
    'Login / Access Failure':'Access issues','Credentials / Username Request':'Access issues',
    'Password Reset':'Password reset','Account Activation':'Activation','New Account / Provisioning':'Activation',
    'App / Software':'App / software','Loop Inquiry / General Info':'General inquiry',
    'Patient Activity Request':'Patient activity','Notification Opt-Out / Messaging Preferences':'Opt-out / messaging',
    'Account Closure / Deactivation':'Account closure','Other Reported Issue':'Other',
  };
  return map[theme] || 'Other';
}

function computeAssessedIssueCategories(issues){
  const counts = {}, keys = {}, examples = {};
  const loopThemes = new Set(DATA.loop_dashboard_themes || []);
  const excluded = new Set(DATA.excluded_themes || []);
  issues.forEach(i=>{
    const theme = i.theme || '';
    if(excluded.has(theme)) return;
    if(loopThemes.size && !loopThemes.has(theme)) return;
    const text = (i.assessed_issue||'').trim();
    if(!text || text.length < 8) return;
    const label = generalizeHighImpactLabel(text, theme);
    counts[label] = (counts[label]||0)+1;
    (keys[label]=keys[label]||[]).push(i.key);
    if(!examples[label]) examples[label] = text;
  });
  const total = Object.values(counts).reduce((n,c)=>n+c,0) || 1;
  const order = DATA.assessed_category_order || ['Access issues','Activation','Forgot password','Password reset',"Didn't receive password","Didn't receive activation email",'Other issue'];
  return Object.entries(counts).map(([name,count])=>({
    name, count,
    pct: Math.round(100*count/total*10)/10,
    issue_keys: keys[name]||[],
    full_name: examples[name]||'',
  })).sort((a,b)=>{
    const ai = order.indexOf(a.name), bi = order.indexOf(b.name);
    if(ai>=0 && bi>=0) return ai-bi;
    if(ai>=0) return -1;
    if(bi>=0) return 1;
    return b.count-a.count;
  }).slice(0, 12);
}

function renderAssessedIssueBars(issues){
  const host = document.getElementById('assessed-issue-bars');
  if(!host) return;
  const assessedIssues = computeAssessedIssueCategories(issues);
  const maxAssessed = Math.max(...assessedIssues.map(t=>t.count), 1);
  const assessedTitle = host.closest('.panel')?.querySelector('h3');
  if(assessedTitle) assessedTitle.textContent = 'Problem Categories';
  const assessedSubtitle = assessedTitle?.nextElementSibling;
  if(assessedSubtitle && assessedSubtitle.tagName === 'P'){
    assessedSubtitle.textContent = 'Common problem types across Loop tickets — click a bar to view tickets';
  }
  const patternsHead = document.querySelector('#issue-patterns .section-head h2');
  if(patternsHead) patternsHead.textContent = 'Issue Patterns';
  const patternsSub = document.querySelector('#issue-patterns .section-head p');
  if(patternsSub) patternsSub.textContent = 'Problem categories, access breakdown, and ticket history trends';
  host.innerHTML = assessedIssues.length
    ? assessedIssues.map((t,i)=>`
    <div class="bar-row" data-keys='${JSON.stringify(t.issue_keys)}' data-title="${esc(t.name)}">
      <div class="bar-label" title="${esc(t.full_name && t.full_name !== t.name ? t.full_name : '')}">${esc(t.name)}</div><div class="bar-track"><div class="bar-fill" style="width:${Math.round(100*t.count/maxAssessed)}%;background:linear-gradient(90deg,${CHART_COLORS[(i+1)%CHART_COLORS.length]},${CHART_COLORS[(i+4)%CHART_COLORS.length]})"></div></div>
      <div class="bar-count">${t.count.toLocaleString()} (${t.pct}%)</div></div>`).join('')
    : '<p style="font-size:.88rem;color:var(--muted)">No categorized issues in the filtered set.</p>';
  host.querySelectorAll('.bar-row').forEach(r=>r.addEventListener('click',()=>showIssues(JSON.parse(r.dataset.keys),r.dataset.title)));
}

function computeAccountTypeBreakdown(issues){
  ensureIssueAccountTypes(issues);
  const labels = DATA.account_type_labels || {patient:'Patient',client_staff:'Client Staff',other:'Unclassified'};
  const buckets = {patient:{count:0,open:0,keys:[],problems:{}},client_staff:{count:0,open:0,keys:[],problems:{}},other:{count:0,open:0,keys:[],problems:{}}};
  issues.forEach(i=>{
    const t = i.account_type || 'other';
    const b = buckets[t] || buckets.other;
    b.count++; b.keys.push(i.key);
    if(isOpen(i)) b.open++;
    const problem = problemLabelForIssue(i);
    b.problems[problem] = (b.problems[problem]||0)+1;
  });
  const total = issues.length || 1;
  const classified = buckets.patient.count + buckets.client_staff.count;
  return {
    types: ['patient','client_staff','other'].map(id=>({
      id, label: labels[id]||id, count: buckets[id].count,
      pct: Math.round(100*buckets[id].count/total*10)/10,
      open_count: buckets[id].open,
      open_rate_pct: buckets[id].count ? Math.round(100*buckets[id].open/buckets[id].count*10)/10 : 0,
      issue_keys: buckets[id].keys,
      by_problem: Object.entries(buckets[id].problems).sort((a,b)=>b[1]-a[1]).slice(0,5).map(([problem,count])=>({problem,count})),
    })),
    total, classified_count: classified,
    unclassified_count: buckets.other.count,
    patient_count: buckets.patient.count, client_staff_count: buckets.client_staff.count,
    patient_pct_of_classified: classified ? Math.round(100*buckets.patient.count/classified*10)/10 : 0,
    client_staff_pct_of_classified: classified ? Math.round(100*buckets.client_staff.count/classified*10)/10 : 0,
  };
}

function renderAccountTypeSection(issues){
  if(!document.getElementById('account-types')) return;
  const breakdown = computeAccountTypeBreakdown(issues);
  const compare = document.getElementById('account-type-compare');
  if(compare){
    const unclassified = breakdown.unclassified_count || 0;
    compare.innerHTML = breakdown.classified_count
      ? `<strong>${breakdown.patient_count.toLocaleString()} patient</strong> (${breakdown.patient_pct_of_classified}%) vs <strong>${breakdown.client_staff_count.toLocaleString()} client staff</strong> (${breakdown.client_staff_pct_of_classified}%) of classified account tickets.${unclassified ? ` ${unclassified.toLocaleString()} tickets could not be classified by account type.` : ''}`
      : 'Account type is inferred from ticket summaries, descriptions, and support notes.';
  }
  const cardsHost = document.getElementById('account-type-cards');
  const classifiedTypes = breakdown.types.filter(t=>t.id!=='other' && t.count>0);
  if(cardsHost){
    cardsHost.innerHTML = classifiedTypes.map(t=>`
      <div class="account-type-card ${t.id}" data-keys='${JSON.stringify(t.issue_keys)}' data-title="${esc(t.label)}">
        <div class="account-type-stat">${t.count.toLocaleString()}</div>
        <div class="account-type-stat-sub">${t.pct}% of Loop tickets · ${t.open_count} open</div>
        <strong style="font-size:.92rem;color:var(--ink)">${esc(t.label)}</strong>
        ${t.by_problem&&t.by_problem.length?`<ul class="account-type-themes">${t.by_problem.map(x=>'<li>'+esc(x.problem)+': '+x.count.toLocaleString()+'</li>').join('')}</ul>`:''}
      </div>`).join('');
    cardsHost.querySelectorAll('.account-type-card').forEach(card=>{
      card.addEventListener('click',()=>showIssues(JSON.parse(card.dataset.keys), card.dataset.title));
    });
  }
  const unclassifiedHost = document.getElementById('account-type-unclassified');
  const unclassifiedType = breakdown.types.find(t=>t.id==='other');
  if(unclassifiedHost){
    if(unclassifiedType && unclassifiedType.count>0){
      unclassifiedHost.innerHTML = `<div class="account-type-unclassified" data-keys='${JSON.stringify(unclassifiedType.issue_keys)}' data-title="Unclassified">
        <strong>${unclassifiedType.count.toLocaleString()} unclassified</strong> (${unclassifiedType.pct}% of Loop tickets) — tickets without a clear patient or client staff account signal. Click to view.
      </div>`;
      unclassifiedHost.querySelector('.account-type-unclassified')?.addEventListener('click', function(){
        showIssues(JSON.parse(this.dataset.keys), this.dataset.title);
      });
    } else {
      unclassifiedHost.innerHTML = '';
    }
  }
  if(classifiedTypes.length){
    makeChart('accountTypeChart','doughnut',
      classifiedTypes.map(t=>t.label), classifiedTypes.map(t=>t.count),
      {bg:['#6366f1','#0891b2'], legend:true});
  }
}

function renderLoopLegacyExtras(){
  if(!isLoopLegacyDashboard()) return;

  const buckets = DATA.resolution_buckets || [];
  if(buckets.length){
    makeChart('resolutionBucketChart','doughnut',
      buckets.map(b=>b.name), buckets.map(b=>b.count),
      {bg:CHART_COLORS.slice(0,buckets.length), legend:true});
  }

  const weekly = DATA.weekly_trend || [];
  if(weekly.length){
    makeChart('weeklyTrendChart','line', weekly.map(w=>w.week), weekly.map(w=>w.count),
      {datasets:[{data:weekly.map(w=>w.count),borderColor:'#0891b2',backgroundColor:'rgba(8,145,178,.18)',fill:true,tension:.3,borderWidth:2,pointRadius:3}],options:{plugins:{legend:{display:false}},scales:{y:{beginAtZero:true,grid:{color:'#e0e7ff'}},x:{grid:{display:false},ticks:{maxRotation:45,minRotation:45,font:{size:9}}}}}});
  }

  const clientStatus = (() => {
    if(!isLoopLegacyDashboard()) return DATA.client_open_closed || [];
    const clients = loopLegacyClients(computeClientInsights(DATA.queries||[], filterLoopDashboardIssues(activeIssues())))
      .filter(c=>c.count>0 && c.name!=='Unattributed')
      .slice(0,12);
    return clients.map(c=>{
      let open=0, closed=0;
      (c.issue_keys||[]).forEach(key=>{
        const issue = DATA.issues[key];
        if(!issue) return;
        if(isOpen(issue)) open++; else closed++;
      });
      const code = (c.code||'').trim();
      const label = code && code!=='—' ? code : (c.name||'Unknown').substring(0,18);
      return {name:label, open, closed, issue_keys:c.issue_keys||[]};
    });
  })();
  if(clientStatus.length){
    makeChart('clientStatusChart','bar',
      clientStatus.map(c=>c.name),
      [],
      {datasets:[
        {label:'Open',data:clientStatus.map(c=>c.open),backgroundColor:'#f43f5e',borderRadius:4},
        {label:'Closed',data:clientStatus.map(c=>c.closed),backgroundColor:'#10b981',borderRadius:4}
      ],
      options:{indexAxis:'y',plugins:{legend:{position:'bottom'}},scales:{x:{stacked:true,beginAtZero:true,grid:{color:'#e0e7ff'}},y:{stacked:true,grid:{display:false}}}}});
  }

  renderAccessBreakdownSection(filterLoopDashboardIssues(activeIssues()));
}

const _renderQueryExplorerOriginal = renderQueryExplorer;
renderQueryExplorer = function(queries){
  if(!isLoopLegacyDashboard()){
    return _renderQueryExplorerOriginal(queries);
  }
  const select = document.getElementById('query-select');
  const detailHost = document.getElementById('query-detail');
  if(!select || !detailHost){
    return _renderQueryExplorerOriginal(queries);
  }
  const prev = select.value;
  select.innerHTML = queries.map(q=>{
    const cfg = STATE.queries[q.id];
    const enabled = cfg?.enabled !== false;
    return `<option value="${esc(q.id)}"${enabled?'':' disabled'}>${esc(q.name)}${enabled?'':' (excluded)'}</option>`;
  }).join('');
  let selectedId = prev && STATE.queries[prev]?.enabled !== false ? prev : queries.find(q=>STATE.queries[q.id]?.enabled !== false)?.id || queries[0]?.id;
  if(selectedId) select.value = selectedId;
  if(!select.dataset.bound){
    select.dataset.bound = '1';
    select.addEventListener('change', ()=> renderQueryExplorerDetail(queries, select.value));
  }
  renderQueryExplorerDetail(queries, select.value);
};

function renderQueryExplorerDetail(queries, qid){
  const detailHost = document.getElementById('query-detail');
  const select = document.getElementById('query-select');
  if(!detailHost) return;
  const q = queries.find(x=>x.id===qid);
  if(!q){
    detailHost.innerHTML = '<p class="qs-empty">No query selected.</p>';
    return;
  }
  const cfg = STATE.queries[q.id] || {enabled:true, from:null, to:null};
  const issues = issuesForQuery(q);
  const openC = issues.filter(isOpen).length;
  const high = issues.filter(isHighPri).length;
  detailHost.innerHTML = `<div class="query-detail-card" data-qid="${esc(q.id)}">
    <div class="query-detail-head">
      <h4>${esc(q.name)}</h4>
      <label class="query-enable-row"><input type="checkbox" class="query-enable" data-qid="${esc(q.id)}" ${cfg.enabled?'checked':''}> Include in dashboard totals</label>
    </div>
    <div class="date-row">
      <div class="field"><label>From</label><input type="date" class="q-from" data-qid="${esc(q.id)}" value="${cfg.from||''}"></div>
      <div class="field"><label>To</label><input type="date" class="q-to" data-qid="${esc(q.id)}" value="${cfg.to||''}"></div>
    </div>
    <div class="query-stats">
      <div class="q-stat"><div class="n">${issues.length.toLocaleString()}</div><div class="l">Volume</div></div>
      <div class="q-stat"><div class="n">${openC.toLocaleString()}</div><div class="l">Open</div></div>
      <div class="q-stat"><div class="n">${high.toLocaleString()}</div><div class="l">High Pri</div></div>
    </div>
    <div class="jql-preview" title="${esc(q.jql)}">${esc(q.jql)}</div>
    <div class="query-actions">
      <button class="btn btn-primary btn-sm q-drill" data-qid="${esc(q.id)}">View tickets</button>
      <button class="btn btn-ghost btn-sm q-reset" data-qid="${esc(q.id)}" style="color:var(--ink);border-color:var(--border)">Reset dates</button>
    </div>
  </div>`;
  detailHost.querySelector('.query-enable')?.addEventListener('change', e=>{
    const id = e.target.dataset.qid;
    STATE.queries[id].enabled = e.target.checked;
    drilldownIssues = null;
    renderAll();
  });
  detailHost.querySelectorAll('.q-from,.q-to').forEach(inp=>inp.addEventListener('change',()=>{
    const id = inp.dataset.qid;
    if(inp.classList.contains('q-from')) STATE.queries[id].from = inp.value || null;
    else STATE.queries[id].to = inp.value || null;
    drilldownIssues = null;
    renderAll();
  }));
  detailHost.querySelector('.q-drill')?.addEventListener('click',()=>{
    showIssues(issuesForQuery(q).map(i=>i.key), q.name);
  });
  detailHost.querySelector('.q-reset')?.addEventListener('click',()=>{
    STATE.queries[q.id].from = q.date_from || DATA.date_defaults?.from;
    STATE.queries[q.id].to = q.date_to || DATA.date_defaults?.to;
    drilldownIssues = null;
    renderAll();
  });
  if(select && select.value !== q.id) select.value = q.id;
}

const _renderAllOriginal = renderAll;
renderAll = function(){
  applyLoopDashboardChrome();
  applyLoopOverviewChrome();
  _renderAllOriginal();
  if(!isLoopLegacyDashboard()) return;
  removeLoopHiddenSections();

  const issues = filterLoopDashboardIssues(activeIssues());
  const clients = loopLegacyClients(computeClientInsights(DATA.queries||[], issues));
  const accountClients = clients.filter(c=>c.count>0 && c.name!=='Unattributed')
    .sort((a,b)=>a.open_rate_pct-b.open_rate_pct)
    .slice(0,20);

  if(accountClients.length){
    makeChart('openRateChart','bar',
      accountClients.map(c=>clientOpenRateLabel(c)),
      accountClients.map(c=>c.open_rate_pct),
      {bg:accountClients.map(c=>c.open_rate_pct>25?'#f43f5e':c.open_rate_pct>10?'#f59e0b':'#10b981'),
       options:{indexAxis:'y',plugins:{legend:{display:false},tooltip:{callbacks:{title:items=>clientOpenRateLabel(accountClients[items[0].dataIndex]),label:ctx=>ctx.parsed.x+'% open ('+(accountClients[ctx.dataIndex]?.open_count||0)+' tickets)'}}},
                scales:{x:{beginAtZero:true,suggestedMax:Math.max(5,...accountClients.map(c=>c.open_rate_pct),1),ticks:{callback:v=>v+'%'},grid:{color:'#e0e7ff'}},y:{grid:{display:false}}}}});
    makeChart('clientChart','bar',
      accountClients.map(c=>clientChartLabel(c)),
      accountClients.map(c=>c.count),
      {bg:accountClients.map((_,i)=>CHART_COLORS[i%CHART_COLORS.length]),options:{indexAxis:'y',plugins:{legend:{display:false}},scales:{x:{beginAtZero:true,grid:{color:'#e0e7ff'}},y:{grid:{display:false}}}}});
    document.getElementById('client-rows').innerHTML=accountClients.map(c=>`
      <tr data-keys='${JSON.stringify(c.issue_keys)}' data-title="${esc(c.name)}">
        <td>${clientTableCell(c)}</td><td>${c.count.toLocaleString()}</td><td>${c.open_count}</td>
        <td>${c.open_rate_pct}%</td><td>${c.high_priority}</td><td>${esc(c.median_resolution_label||'—')}</td>
        <td>${esc(c.top_theme||'—')}</td><td class="risk-${c.risk}">${c.risk.toUpperCase()}</td>
      </tr>`).join('');
    document.querySelectorAll('#client-rows tr').forEach(tr=>tr.addEventListener('click',()=>showIssues(JSON.parse(tr.dataset.keys),tr.dataset.title)));
  }

  const clientsHead = document.querySelector('#clients .section-head p');
  if(clientsHead && !isLoopLegacyDashboard()) clientsHead.textContent='Volume and open rate by client — derived from ticket summary facility codes';
  const openRateTitle = document.querySelector('#clients .panel:nth-child(2) h3');
  if(openRateTitle) openRateTitle.textContent='Open Rate by Client (derived)';

  renderAccountTypeSection(issues);
  renderAssessedIssueBars(issues);
  renderLoopLegacyExtras();
};
/* END LOOP_LEGACY_DASHBOARD */
"""


def _replace_section(html: str, section_id: str, new_content: str) -> str:
    start_marker = f'<section id="{section_id}">'
    start = html.find(start_marker)
    if start < 0:
        return html
    end = html.find("  </section>", start)
    if end < 0:
        return html
    return html[:start] + new_content.strip() + "\n" + html[end + len("  </section>") :]


def _extract_section_block(section_html: str, section_id: str) -> str:
    marker = f'<section id="{section_id}">'
    start = section_html.find(marker)
    if start < 0:
        return ""
    end = section_html.find("  </section>", start)
    if end < 0:
        return ""
    return section_html[start : end + len("  </section>")]


def patch_html(html: str, data: dict[str, Any]) -> str:
    html = _replace_data_json(html, data)

    nav_start = html.find("<nav>")
    nav_end = html.find("</nav>", nav_start)
    if nav_start >= 0 and nav_end >= 0 and 'href="#recommendations"' in html[nav_start:nav_end]:
        html = html[:nav_start] + LOOP_NAV_HTML.strip() + html[nav_end + len("</nav>") :]

    if 'id="overview"' in html and 'id="kpi-grid"' not in html:
        html = html.replace(
            '    <ul class="summary-list" id="exec-summary"></ul>\n  </section>',
            '    <ul class="summary-list" id="exec-summary"></ul>\n' + OVERVIEW_KPI_BLOCK + "\n  </section>",
            1,
        )
    elif 'id="overview"' in html and OVERVIEW_KPI_BLOCK.strip() not in html.split('id="overview"')[1].split('</section>')[0]:
        html = html.replace(
            '    <ul class="summary-list" id="exec-summary"></ul>',
            '    <ul class="summary-list" id="exec-summary"></ul>\n' + OVERVIEW_KPI_BLOCK,
            1,
        )
    if 'id="kpi-grid"' in html and 'id="kpis"' in html:
        html = re.sub(
            r'(<section id="kpis">[\s\S]*?)<div class="kpi-grid" id="kpi-grid"></div>\s*',
            r"\1",
            html,
            count=1,
        )
        html = html.replace(
            '<div class="section-head"><h2>Executive Summary</h2><p>Key narrative for this reporting period</p></div>',
            '<div class="section-head"><h2>Overview</h2><p>Executive summary and portfolio health metrics — click any KPI to drill down</p></div>',
            1,
        )

    if 'id="query-select"' not in html:
        queries_start = html.find('  <section id="queries">')
        if queries_start >= 0:
            queries_end = html.find("  </section>", queries_start)
            if queries_end >= 0:
                html = html[:queries_start] + QUERIES_SECTION_HTML.strip() + html[queries_end + len("  </section>") :]

    if 'id="issue-patterns"' in html and 'id="assessed-issue-bars"' not in html.split('id="issue-patterns"')[1].split('</section>')[0]:
        block = _extract_section_block(CUSTOM_SECTION_HTML, "issue-patterns")
        if block:
            html = _replace_section(html, "issue-patterns", block)

    if 'id="account-types"' in html and 'accountTypeByPriorityChart' in html:
        block = _extract_section_block(CUSTOM_SECTION_HTML, "account-types")
        if block:
            html = _replace_section(html, "account-types", block)

    if 'id="issue-patterns"' not in html:
        html = html.replace('  <section id="issues">', CUSTOM_SECTION_HTML + '\n  <section id="issues">', 1)
    elif 'id="account-types"' not in html:
        html = html.replace('  <section id="issue-patterns">', CUSTOM_SECTION_HTML.split('<section id="issue-patterns">')[0] + '  <section id="issue-patterns">', 1)
    if 'id="access-breakdown-host"' not in html and 'id="issue-patterns"' in html:
        html = html.replace(
            '  </section>\n\n  <section id="issues">',
            '    <div id="access-breakdown-host"></div>\n  </section>\n\n  <section id="issues">',
            1,
        )
        if 'id="access-breakdown-host"' not in html:
            html = html.replace(
                '  </section>\n  <section id="issues">',
                '    <div id="access-breakdown-host"></div>\n  </section>\n  <section id="issues">',
                1,
            )
    if 'id="account-type-unclassified"' not in html and 'id="account-type-cards"' in html:
        html = html.replace(
            '    <div class="account-type-grid" id="account-type-cards"></div>\n  </section>',
            '    <div class="account-type-grid" id="account-type-cards"></div>\n    <div id="account-type-unclassified"></div>\n  </section>',
            1,
        )
        if 'id="account-type-unclassified"' not in html:
            html = html.replace(
                '<div class="account-type-grid" id="account-type-cards"></div>',
                '<div class="account-type-grid" id="account-type-cards"></div>\n    <div id="account-type-unclassified"></div>',
                1,
            )
    _priorities_nav = '  <a href="#query-summaries">Priorities</a>\n'
    if 'href="#query-summaries">Priorities' not in html:
        for old_nav in (
            '  <a href="#query-summaries">Dev Priorities</a>\n',
            '  <a href="#query-summaries">Development Priorities</a>\n',
            '  <a href="#query-summaries">Engineering Priorities</a>\n',
            '  <a href="#query-summaries">Problem Types</a>\n',
            '  <a href="#query-summaries">Query Summaries</a>\n',
        ):
            if old_nav in html:
                html = html.replace(old_nav, _priorities_nav, 1)
                break
    if '<h2>Priorities</h2>' not in html and 'id="query-summaries"' in html:
        for old_h2 in (
            'Query Summaries',
            'Problem Types',
            'Dev Priorities',
            'Development Priorities',
            'Engineering Priorities',
        ):
            marker = f'<section id="query-summaries">\n    <div class="section-head"><h2>{old_h2}</h2>'
            if marker in html:
                html = html.replace(
                    marker,
                    '<section id="query-summaries">\n    <div class="section-head"><h2>Priorities</h2>',
                    1,
                )
                break
        html = html.replace(
            '<p>Common issues identified per query for the selected period — expand each query for details</p>',
            '<p>Widespread Loop problems ranked by volume — click to view tickets</p>',
            1,
        )
        html = html.replace(
            '<p>Engineering investment areas ranked by ticket volume — click to view tickets</p>',
            '<p>Widespread Loop problems ranked by volume — click to view tickets</p>',
            1,
        )
        html = html.replace(
            '<p>Development priorities ranked by ticket volume — click to view tickets</p>',
            '<p>Widespread Loop problems ranked by volume — click to view tickets</p>',
            1,
        )
    html = html.replace('  <a href="#themes">Themes</a>\n', '', 1)
    html = html.replace('  <a href="#themes">Problems</a>\n', '', 1)
    themes_match = re.search(r"\s*<section id=\"themes\">", html)
    if themes_match:
        themes_start = themes_match.start()
        themes_end = html.find("</section>", themes_start)
        if themes_end >= 0:
            close_len = len("</section>")
            html = html[:themes_start] + THEMES_SECTION_HTML.strip() + "\n" + html[themes_end + close_len :]
    html = re.sub(
        r"(?:if\(document\.getElementById\('theme-bars'\)\))+document\.getElementById\('theme-bars'\)\.innerHTML=themes\.map",
        "if(document.getElementById('theme-bars'))document.getElementById('theme-bars').innerHTML=themes.map",
        html,
        count=1,
    )
    while "if(document.getElementById('theme-bars'))if(document.getElementById('theme-bars'))" in html:
        html = html.replace(
            "if(document.getElementById('theme-bars'))if(document.getElementById('theme-bars'))",
            "if(document.getElementById('theme-bars'))",
            1,
        )
    guarded_theme_bars = "if(document.getElementById('theme-bars'))document.getElementById('theme-bars').innerHTML=themes.map"
    if guarded_theme_bars not in html and "document.getElementById('theme-bars').innerHTML=themes.map" in html:
        html = html.replace(
            "document.getElementById('theme-bars').innerHTML=themes.map",
            guarded_theme_bars,
            1,
        )
    while "if(document.getElementById('assessed-issue-bars'))if(document.getElementById('assessed-issue-bars'))" in html:
        html = html.replace(
            "if(document.getElementById('assessed-issue-bars'))if(document.getElementById('assessed-issue-bars'))",
            "if(document.getElementById('assessed-issue-bars'))",
            1,
        )
    for _old, _new in (
        (
            'Client Staff vs Patient Loop account issues — click a card to view tickets',
            'Patient vs client staff Loop accounts — click a card to view tickets',
        ),
        ('<h3>Issues by Account Type</h3>', '<h3>Patient vs Client Staff</h3>'),
        ('<h3>Account Type by Priority Area</h3>', '<h3>By Priority Area</h3>'),
    ):
        html = html.replace(_old, _new)
    if ".qs-intro" not in html:
        html = html.replace("</style>", CUSTOM_CSS + "\n</style>", 1)
    elif ".query-select-panel" not in html or "#insights{display:none" not in html:
        html = html.replace(
            "</style>",
            """
#insights,#themes,#operations,#recommendations,#kpis,#query-metrics{display:none!important}
nav a[href="#insights"],nav a[href="#themes"],nav a[href="#operations"],nav a[href="#recommendations"],nav a[href="#kpis"]{display:none!important}
.query-select-panel{padding:1.25rem}
.query-select-row{display:flex;flex-direction:column;gap:.35rem;margin-bottom:1rem}
.query-select-row label{font-size:.72rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:700}
.query-select{width:100%;max-width:640px;padding:.6rem .75rem;border:2px solid var(--border);border-radius:10px;font-family:inherit;font-size:.88rem;font-weight:600;color:var(--ink);background:#fff;cursor:pointer}
.query-select:focus{outline:none;border-color:var(--violet);box-shadow:0 0 0 3px rgba(124,58,237,.15)}
.query-detail-card{background:#f8fafc;border:2px solid var(--border);border-radius:12px;padding:1.1rem 1.2rem}
.query-detail-head{display:flex;justify-content:space-between;align-items:start;gap:1rem;margin-bottom:1rem;flex-wrap:wrap}
.query-detail-head h4{font-size:1rem;color:var(--ink);font-weight:800;flex:1;line-height:1.35}
.query-enable-row{display:flex;align-items:center;gap:.5rem;font-size:.84rem;color:var(--slate);font-weight:600}
.query-enable-row input{width:18px;height:18px;cursor:pointer}
</style>""",
            1,
        )
    elif "#products{display:none" not in html:
        html = html.replace("</style>", "\n#products{display:none!important}\nnav a[href=\"#products\"]{display:none!important}\n.issue-table.loop-only th:nth-child(3),.issue-table.loop-only td:nth-child(3){display:none}\n</style>", 1)
    if ".account-type-grid" not in html:
        account_css = """
.account-type-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:1rem;margin-top:1rem}
.account-type-card{background:var(--card);border:2px solid var(--border);border-radius:14px;padding:1.1rem 1.2rem;box-shadow:var(--shadow);cursor:pointer;transition:transform .15s,box-shadow .15s;border-top:5px solid var(--indigo)}
.account-type-card:hover{transform:translateY(-2px);box-shadow:0 16px 40px rgba(79,70,229,.15)}
.account-type-card.patient{border-top-color:var(--indigo)}.account-type-card.client_staff{border-top-color:var(--cyan)}.account-type-card.other{border-top-color:var(--muted)}
.account-type-stat{font-family:"JetBrains Mono",monospace;font-size:1.75rem;font-weight:800;color:var(--ink);line-height:1}
.account-type-stat-sub{font-size:.78rem;color:var(--muted);margin:.25rem 0 .65rem}
.account-type-themes{font-size:.8rem;color:var(--slate);margin-top:.55rem;line-height:1.55}
.account-type-themes li{margin:.2rem 0}
.account-type-compare{background:#f8fafc;border:2px solid var(--border);border-radius:12px;padding:1rem 1.15rem;margin-bottom:1rem;font-size:.88rem;line-height:1.65;color:var(--slate)}
.account-type-compare strong{color:var(--ink)}
.account-type-unclassified{margin-top:1rem;padding:.85rem 1rem;background:#f8fafc;border:1px dashed var(--border);border-radius:10px;font-size:.84rem;color:var(--muted);cursor:pointer;line-height:1.55}
.account-type-unclassified:hover{background:#eef2ff;color:var(--slate)}
.account-type-unclassified strong{color:var(--ink)}
"""
        html = html.replace("</style>", account_css + "\n</style>", 1)
    elif ".account-type-unclassified{margin" not in html:
        html = html.replace(
            "</style>",
            """
.account-type-unclassified{margin-top:1rem;padding:.85rem 1rem;background:#f8fafc;border:1px dashed var(--border);border-radius:10px;font-size:.84rem;color:var(--muted);cursor:pointer;line-height:1.55}
.account-type-unclassified:hover{background:#eef2ff;color:var(--slate)}
.account-type-unclassified strong{color:var(--ink)}
</style>""",
            1,
        )
    for old_account_head, new_account_head in (
        (
            '<p>Client Staff vs Patient Loop account issues — click a card to view tickets</p>',
            '<p>Patient vs client staff Loop accounts — click a card to view tickets</p>',
        ),
        (
            '<p>Client staff vs patient Loop account issues — click a card to view tickets</p>',
            '<p>Patient vs client staff Loop accounts — click a card to view tickets</p>',
        ),
    ):
        html = html.replace(old_account_head, new_account_head, 1)
    for old_chart_title, new_chart_title in (
        ('<h3>Issues by Account Type</h3>', '<h3>Patient vs Client Staff</h3>'),
        ('<h3>Account Type by Priority Area</h3>', '<h3>By Priority Area</h3>'),
    ):
        html = html.replace(old_chart_title, new_chart_title, 1)
    for old_assessed_title, new_assessed_title in (
        ('<h3>Common Assessed Issues</h3>', '<h3>Problem Categories</h3>'),
    ):
        html = html.replace(old_assessed_title, new_assessed_title, 1)
    html = html.replace(
        '<p style="font-size:.8rem;color:var(--muted);margin-bottom:.75rem">Repeated problem statements identified across tickets</p>',
        '<p style="font-size:.8rem;color:var(--muted);margin-bottom:.75rem">Tickets grouped into common problem types (access, activation, password) — click a bar to view tickets</p>',
        1,
    )
    loop_start = "/* LOOP_LEGACY_DASHBOARD */"
    loop_end = "/* END LOOP_LEGACY_DASHBOARD */"
    if loop_start in html and loop_end in html:
        start = html.index(loop_start)
        end = html.index(loop_end) + len(loop_end)
        html = html[:start] + CUSTOM_JS.strip() + html[end:]
    elif "isLoopLegacyDashboard" not in html:
        html = html.replace("\ninitState();\nrenderAll();", CUSTOM_JS + "\ninitState();\nrenderAll();", 1)

    return html


def _html_is_loop_legacy(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    return "loop_legacy" in text or "LOOP_LEGACY_DASHBOARD" in text


def find_dashboard_html(output_dir: Path) -> Path:
    """Locate the leadership dashboard HTML in an output directory."""
    html_files = sorted(output_dir.glob("*.html"), key=lambda p: p.stat().st_size, reverse=True)
    if not html_files:
        raise FileNotFoundError(f"No dashboard HTML found in {output_dir}")

    for path in html_files:
        if _html_is_loop_legacy(path):
            return path

    for name in ("Legacy Loop Issues25-26.html", "leadership-dashboard.html"):
        path = output_dir / name
        if path.exists():
            return path
    return html_files[0]


def is_loop_legacy_output(output_dir: Path) -> bool:
    """Return True when an output folder is a Loop legacy dashboard report."""
    meta_path = output_dir / "queries.json"
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}
        title = (meta.get("title") or "").lower()
        if "loop" in title:
            return True
        for query in meta.get("queries") or []:
            jql = query.get("jql") or ""
            if '"Product Name" = Loop' in jql or '"Product Name"=Loop' in jql:
                return True

    for path in output_dir.glob("*.html"):
        if _html_is_loop_legacy(path):
            return True
    return False


def resolve_loop_queries_path(output_dir: Path) -> Path | None:
    """Find the .queries file that matches a Loop legacy output folder."""
    default = Path(__file__).resolve().parents[1] / "new queries" / "Loop-report.queries"
    meta_path = output_dir / "queries.json"
    title = ""
    if meta_path.exists():
        try:
            title = json.loads(meta_path.read_text(encoding="utf-8")).get("title") or ""
        except json.JSONDecodeError:
            title = ""

    queries_dir = Path(__file__).resolve().parents[1] / "new queries"
    if title and queries_dir.is_dir():
        for path in sorted(queries_dir.glob("*.queries")):
            try:
                loaded = load_leadership_input(path)
            except Exception:
                continue
            if loaded.title.strip().lower() == title.strip().lower():
                return path

    return default if default.exists() else None


def maybe_enhance_loop_dashboard(
    output_dir: Path,
    *,
    queries_path: Path | None = None,
    html_path: Path | None = None,
) -> Path | None:
    """Apply Loop legacy customizations when this output folder is a Loop report."""
    if not is_loop_legacy_output(output_dir):
        return None
    return enhance_dashboard_instance(
        output_dir,
        queries_path=queries_path or resolve_loop_queries_path(output_dir),
        html_path=html_path,
    )


def enhance_dashboard_instance(
    output_dir: Path,
    *,
    queries_path: Path | None = None,
    html_path: Path | None = None,
) -> Path:
    html_path = html_path or find_dashboard_html(output_dir)
    if not html_path.exists():
        raise FileNotFoundError(f"Dashboard not found: {html_path}")

    queries_path = queries_path or Path(__file__).resolve().parents[1] / "new queries" / "Loop-report.queries"
    html = html_path.read_text(encoding="utf-8")
    json_text, _, _ = _extract_data_json(html)
    data = json.loads(json_text)
    data = enhance_data(data, output_dir, queries_path)
    patched = patch_html(html, data)
    html_path.write_text(patched, encoding="utf-8")
    return html_path


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    if not argv:
        print("Usage: python -m jira_report.enhance_dashboard_instance OUTPUT_DIR [QUERIES_FILE]")
        return 1
    output_dir = Path(argv[0])
    queries_path = Path(argv[1]) if len(argv) > 1 else None
    path = enhance_dashboard_instance(output_dir, queries_path=queries_path)
    print(f"Enhanced dashboard: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
