"""Assess each ticket from full context (summary, description, comments) and assign a theme."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

# Opt-out / closure — scored from summary + description + extracted problem (summary alone is misleading).
LOOP_OPTOUT_CLOSURE_THEMES: list[tuple[str, str, int]] = [
    (
        "Notification Opt-Out / Messaging Preferences",
        r"\b(opt(?:ing)?\.?\s*out(?:\s+of)?\s+(?:loop|getwell|messages?)|"
        r"no longer (?:want|receive|wish).{0,30}(?:notifications?|messages?|texts?|sms|loop)|"
        r"stop (?:receiving|getting).{0,25}(?:notifications?|messages?|texts?|sms|loop)|"
        r"(?:don.?t|does not) want.{0,30}(?:notifications?|messages?|texts?|sms|loop|participat\w*)|"
        r"turn(?:ing)? off.{0,20}(?:notifications?|messages?)|"
        r"disable.{0,15}(?:messages?|notifications?|loop)|unsubscribe|"
        r"opting out of loop messages?)\b",
        18,
    ),
    (
        "Account Closure / Deactivation",
        r"\b(close.{0,12}loop|close account|opt(?:ing)?\.?\s*out.{0,15}loop|loop closure|"
        r"delete.{0,15}loop|wants? out of loop|deactivate.{0,20}account|"
        r"disable.{0,15}(?:account|loop))\b",
        15,
    ),
]

# Loop account-access themes — scored from problem + body; summary titles are often generic.
LOOP_PROBLEM_THEMES: list[tuple[str, str, int]] = [
    ("Account Activation", r"\b(loop account activation|loop activation|account activation|activating loop|activate.{0,25}(?:loop|account)|unable to activate|activation link|needs.{0,15}activat)\b", 12),
    ("Password Reset", r"\b(password reset|reset password|forgot.{0,20}password|reset link|reset email|temporary password|forgot password option)\b", 12),
    ("Credentials / Username Request", r"\b(username\s*/\s*password|username and password|username.?/ ?password|need.{0,20}credentials|loop credentials|don't know.{0,25}(password|credentials|username))\b", 11),
    (
        "Login / Access Failure",
        r"\b(access to loop|loop account access|loop access|unable to (?:log|sign|access)|"
        r"not able to (?:log|sign)|cannot (?:log|sign)|can't (?:log|sign)|login to loop|sign.?in to loop|"
        r"locked out|account locked|lockout|lock.?out|too many.{0,20}(?:failed )?login|log into loop|"
        r"loop login page|login page)\b",
        12,
    ),
    ("New Account / Provisioning", r"\b(no loop account|create.{0,20}loop account|new loop account|needs.{0,15}account|provision.{0,20}user)\b", 10),
    (
        "Loop Inquiry / General Info",
        r"\b(loop inquiry|(?:^|\s)inquiry(?:\s|$)|appointment inquiry|profile inquiry|"
        r"loop account question|general information|information request|general info)\b",
        12,
    ),
    ("Patient Activity Request", r"\bpatient activity request\b", 10),
]

# (theme name, pattern, weight) — higher weight = stronger signal
THEME_SCORES: list[tuple[str, str, int]] = [
    ("Pillow Speaker / Call Bell", r"\b(pillow speaker|call bell|callbell|nurse call|bedside control|handset)\b", 5),
    ("Integration / Interface / HL7", r"\b(hl7|adt feed|rhapsody|tcp_deliv|cerner|meditech|epic integration|interface down|adt message)\b", 5),
    ("Monitoring / Alerts", r"\b(icinga|monitoralert|sysintegration|wildfly|heap space|kafka queue|jboss|critical alert|warning alert)\b", 4),
    ("Monitoring / Alerts", r"\b(appplc|appplcstatus|alive displaydevices|displaydevices)\b", 6),
    ("Monitoring / Alerts", r"\bhello\s*inbox\b", 4),
    # TV sub-themes — specific patterns before generic catch-all
    ("TV No Signal / Black Screen", r"\b(no signal|no video feed|no picture|blank screen|black screen|no video)\b", 7),
    ("TV No Signal / Black Screen", r"\b(tv|television|\bstv\b).{0,40}(black screen|no picture|no signal)\b", 7),
    ("TV No Signal / Black Screen", r"\b(no display|only sound|display just sound)\b", 7),
    ("TV Power / Won't Turn On", r"\b(will not turn on|won.?t turn on|not turning on|will not power|won.?t power|not power|no power)\b", 7),
    ("TV Power / Won't Turn On", r"\btv\b.{0,35}(not power|won.?t power|will not power|will not turn|turn on|turn off|power on|unit not)\b", 7),
    ("TV Audio / No Sound", r"\b(no audio|no sound|audio out|sound not working|volume not|not hearing.{0,20}audio|no volume|volume.{0,15}(?:not|no|won't|will not))\b", 7),
    ("TV Channels / Guide Issues", r"\b(tv channel|channel guide|no channels|guide not|channel issue|tv channels?|unable to watch|guest tv)\b", 7),
    ("TV Channels / Guide Issues", r"\btv\b.{0,35}(channels?|guide)\b", 6),
    ("TV Remote / Pairing Issues", r"\b((?:tv|room|mobile)\s*remote|remote.{0,25}(?:tv|television|procentric|pair|sync|not working|not syncing))\b", 7),
    ("Screen Mirroring / Casting", r"\b(screen mirror|screen mirroring|mirroring|casting|cast to|cast from)\b", 7),
    ("TV Frozen / Stuck", r"\b(frozen tv|tv frozen|frozen stv|stv frozen|tv stuck)\b", 7),
    ("TV Frozen / Stuck", r"\b(?:(?:tv|television|\bstv\b)\s+(?:is|was|has been|keeps getting|got)\s+(?:frozen|stuck)|(?:stuck|frozen)\s+on)\b", 7),
    ("TV Frozen / Stuck", r"\b(?:(?:tv|television|home)\s+(?:screen|icon|logo)\s+(?:is\s+)?(?:frozen|stuck|not loading|will not load))\b", 7),
    ("TV Frozen / Stuck", r"\b(?:surf the web|web browser).{0,40}(?:frozen|stuck|not load|will not load|loading screen)\b", 7),
    ("TV Frozen / Stuck", r"\b(?:loading screen|getwell one moment).{0,30}(?:frozen|stuck|will not load|not load)\b", 7),
    ("TV Frozen / Stuck", r"\b(?:tv|television|\bstv\b).{0,25}(?:locked up|not responding)\b", 7),
    ("TV Down / Offline", r"\b(tv down|stv down|down tv|down stv|television down|tv offline|stv offline|widespread tv)\b", 7),
    ("TV Down / Offline", r"\b(tv|television|\bstv\b).{0,25}(down|offline)\b", 7),
    ("TV Unregister / Registration", r"\b(unregister|registration|register (?:stv|tv|device)|wrong button during regist)\b", 7),
    ("TV GWN Unavailable", r"\b(gwn unavailable|getwell unavailable|gwn application is not|gw unavailable|getwell down)\b", 7),
    ("TV GWN Unavailable", r"\b(not connecting to gwn|will not connect to get well|connect to get well)\b", 7),
    ("TV Display / Menu Issues", r"\b(not displaying|displayed location|movie poster)\b", 7),
    ("TV Display / Menu Issues", r"\b(?:tv|television|\bstv\b|patient room|get well).{0,40}\b(menu|error message)\b|\b(menu|error message)\b.{0,40}(?:tv|television|\bstv\b|patient room)\b", 7),
    ("TV Internet / Connectivity", r"\b(cannot connect to internet|offline and cannot connect|not connect to internet)\b", 7),
    ("TV Hardware / Replacement", r"\b(replacing the television|parts for a get well tv|parts for|new tv|new television|needs replaced)\b", 7),
    ("TV Education / Bypass", r"\b(request bypass|bypass education|intro video will not|education video|mandatory education)\b", 7),
    ("Patient TV App / Procentric", r"\b(procentric|patient room tv app|tv app|get well tv app|careboard tv|get well tv)\b", 7),
    ("Patient TV App / Procentric", r"\b(lg tv|samsung tv|procentric|hdmi|set.?top|tv logs|tvs down)\b", 5),
    ("Other TV Issue", r"\b(patient room tv|tv station|television|entertainment|\bstv\b)\b", 3),
    ("Other TV Issue", r"\b(tv|television).{0,40}(not working|reboot|reset|issue|troubleshoot)\b", 3),
    ("Network / Connectivity", r"\b(wifi|wi-fi|vlan|firewall|\bvpn\b|dns|network outage|no connectivity|switch offline)\b", 4),
    ("Login / Access Failure", r"\b(sso|saml|login failed|locked out|authentication|sign.?in|unable to log(?:in)?|login to loop|forgot.{0,12}password)\b", 4),
    ("Rounds+ / Application", r"\brounds\+|\brounds plus\b|\brounds system\b", 5),
    ("Room Assignment / ADT", r"\b(room assignment|bed swap|patient move|census|occupancy|adt mismatch)\b", 4),
    ("Patient Education / Content", r"\b(patient education|care plan|discharge survey|orientation video|welcome video|education prompt)\b", 4),
    ("Phone", r"\b(contact method.?phone|phone call|voip|call quality|dial tone|no one on the line)\b", 4),
    ("Printing", r"\b(printer|printing)\b", 4),
    ("Configuration / Setup", r"\b(provision|provisioning|deploy|install|mapping|template|configuration change)\b", 3),
    ("Device Hardware", r"\b(tablet|ipad|instapower|battery|charger|hardware replacement|keyboard pairing|remote is not syncing)\b", 4),
    ("App / Software", r"\b(software defect|application error|crash|exception|stack trace|navtool|loop account|pixelated|homescreen|home screen|display issue)\b", 4),
    ("Training / How-To", r"\b(training request|how to|walkthrough|instruction guide)\b", 3),
    ("Change Request", r"\b(change request|changemgmt|content change|tile change)\b", 5),
    ("T2 Escalation", r"\b(escalat|tier 2|t2 support|msosupportt2)\b", 4),
    ("Patient Education / Content", r"\b(video mapping|map.{0,20}video|custom video|add.{0,20}video|education video)\b", 5),
    ("Configuration / Setup", r"\b(bedlist|bed list|rename.{0,20}bed|room list|unit mapping|workflow.{0,20}unit)\b", 5),
    ("Configuration / Setup", r"\b(add users?|user access|new user|provision user|grant access)\b", 4),
    ("Device Hardware", r"\b(down device|device down|device offline|tablet down|ipad down|not powering)\b", 5),
    ("Phone", r"\b(contacting family|patient call|phone call from patient|call patient)\b", 4),
    ("Integration / Interface / HL7", r"\b(wrong patient name|patient name.{0,30}showing|adt|hl7)\b", 4),
    # --- General Support refinements (from portfolio analysis) ---
    ("Login / Access Failure", r"\b(access to loop|loop access|username.?/ ?password)\b", 6),
    ("App / Software", r"\b(getwell loop|docent|appointment reminder|meal ordering|loop application)\b", 5),
    ("App / Software", r"\bwrong number.{0,50}(reminder|loop|docent|appointment)\b", 5),
    ("Pillow Speaker / Call Bell", r"\b(pillowspeaker|pillow speaker malfunction|pillow speaker issue)\b", 6),
    ("Device Hardware", r"\b(pairing keyboard|keyboard not working|keyboard pairing|mobile remote|pair.{0,20}keyboard)\b", 5),
    ("Configuration / Setup", r"\b(unregister device|register device|device registration|unregister devices|internet restriction)\b", 5),
    ("Patient Education / Content", r"\b(patient activity request|bypass education|mandatory education|education videos?|tv orientation)\b", 5),
    ("Phone", r"\b(wrong number|caller hung up|trying to reach internal it|trying to reach doctor|misdirected call|transferred call)\b", 4),
    ("Phone", r"\b(voicemail|fax|insurance benefit|united health care|trying to reach doctor)\b", 3),
    ("Configuration / Setup", r"\b(reboot request|power cycle request|tv unregister|unregister tv|persona|service request tile|update tile)\b", 4),
    ("Patient Education / Content", r"\b(food menus?|unable to order meals|meal order(?:ing)?|select meals|order meals|remove.{0,15}video|custom screensaver|video not appearing)\b", 5),
    ("Device Hardware", r"\b(keyboard batteries?|signal purple light)\b", 4),
    ("Integration / Interface / HL7", r"\b(missing patient name|patient not admitted|patient information not displaying|medication displaying incorrectly)\b", 5),
    ("Network / Connectivity", r"\b(gwn is unavailable|site-wide disconnect|get well down|power outage|unavailable)\b", 4),
    ("App / Software", r"\b(pop up|pop-up|report link broken|notification on ticket)\b", 3),
    ("Configuration / Setup", r"\b(ldap bind|report request|qr code update|rename ga)\b", 3),
]

# Strong summary-only signals — outweigh noisy comment matches (e.g. "tv was not frozen").
SUMMARY_TV_THEME_PATTERNS: list[tuple[str, str, int]] = [
    ("TV Audio / No Sound", r"\b(no audio|no sound|volume)\b", 14),
    ("TV No Signal / Black Screen", r"\b(no signal|black screen|no picture|no video)\b", 14),
    ("TV Power / Won't Turn On", r"\b(will not turn|won.?t turn|not turn(?:ing)? on|not power|won.?t power|no power)\b", 14),
    ("TV Channels / Guide Issues", r"\b(?:tv\s+)?channels?\b|\bchannel guide\b|\bguide\b", 10),
]

LABEL_THEMES: dict[str, str] = {
    "monitoralert": "Monitoring / Alerts",
    "instapower": "Device Hardware",
}

# Routing / queue labels — never used as issue themes (not the reported problem)
ROUTING_LABELS = frozenset({"msosupportt1", "msosupportt2", "t2esc"})

ISSUE_TYPE_THEMES: dict[str, str] = {
    "inpatient configuration": "Configuration / Setup",
    "ambulatory configuration": "Configuration / Setup",
    "digital media configuration": "Configuration / Setup",
    "interface configuration": "Integration / Interface / HL7",
    "client managed configuration": "Configuration / Setup",
    "it help": "Support / IT Help",
}

GENERIC_SUMMARY_RE = re.compile(
    r"^(hello\s*inbox|icinga|wildfly alert|monitoring alert|getwellnetwork caught|request for quotation|vendor information)\b",
    re.I,
)

BOILERPLATE_RE = re.compile(
    r"(we are pleased to inform you|created from e-mail|do not reply|unsubscribe|"
    r"system-status|wildfly run gather|chaney@|jparker@|screenshot \d)",
    re.I,
)

RESOLUTION_COMMENT_RE = re.compile(
    r"\b(verified working|issue resolved|closing ticket|no further action|"
    r"customer confirmed|thank you for (?:your|the)|please let us know if you need|"
    r"ticket (?:has been )?closed|resolved as|workaround provided|"
    r"escalated to tier|assigned to|status changed to)\b",
    re.I,
)

MISLEADING_LOOP_SUMMARY_RE = re.compile(
    r"^(?:access to loop|loop access|loop account access|username/?password for loop|"
    r"loop login|sign into loop|close loop\.?|stop loop)\b",
    re.I,
)

PROBLEM_PATTERNS = [
    re.compile(r"summary of issue:\s*(.+?)(?:\n\n|\Z)", re.I | re.S),
    re.compile(r"general\s*\*?summary of issue\*?:\s*(.+?)(?:\n\n|\Z)", re.I | re.S),
    re.compile(r"incident #?\s*\d+[^:]*summary:\s*(.+?)(?:\n\n|\Z)", re.I | re.S),
    re.compile(r"caller stated[:\s]+(.+?)(?:\n\n|\.(?:\s|$))", re.I | re.S),
    re.compile(r"reports?(?:ed)? that\s+(.+?)(?:\.(?:\s|$)|\n)", re.I | re.S),
    re.compile(r"issue:\s*(.+?)(?:\n|$)", re.I),
    re.compile(r"problem:\s*(.+?)(?:\n|$)", re.I),
    re.compile(r"unable to\s+(.+?)(?:\.(?:\s|$)|\n)", re.I),
    re.compile(r"not able to\s+(.+?)(?:\.(?:\s|$)|\n)", re.I),
    re.compile(r"not working[:\s]+(.+?)(?:\.(?:\s|$)|\n)", re.I),
]


@dataclass
class IssueAssessment:
    theme: str
    assessed_issue: str
    evidence: list[str] = field(default_factory=list)
    confidence: int = 0


@dataclass
class ScoringContexts:
    """Layered ticket text for weighted theme scoring."""

    summary: str
    body: str
    problem: str
    hello_subject: str
    full: str
    enriched: str
    generic_summary: bool = False


def _labels(issue: dict[str, str]) -> set[str]:
    return {
        label.strip().lower()
        for label in (issue.get("labels") or "").split(",")
        if label.strip()
    }


def _strip_site_prefix(summary: str) -> str:
    text = re.sub(r"^[A-Z0-9-]+:\s*", "", summary).strip()
    text = re.sub(r"^hello\s*inbox:\s*[A-Z0-9-]+\s*-\s*", "", text, flags=re.I).strip()
    return text


def _hello_inbox_subject(summary: str) -> str:
    match = re.search(r"hello\s*inbox:\s*[A-Z0-9-]+\s*-\s*(.+)$", summary, re.I)
    return match.group(1).strip() if match else ""


def clean_text(text: str) -> str:
    if not text:
        return ""
    text = re.sub(r"!([^!|]+)(?:\|thumbnail)?!", " ", text)
    text = re.sub(r"\[\d{4}-\d{2}-\d{2}[^\]]*\]\s*[^:\n]+:\s*", "\n", text)
    text = re.sub(r"== Created from e-mail[^=]+==", " ", text, flags=re.I)
    text = re.sub(r"\{code[^}]*\}.*?\{code\}", " ", text, flags=re.S)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _is_generic_or_misleading_summary(summary: str, stripped: str = "") -> bool:
    if re.match(
        r"^(icinga|wildfly alert|monitoring alert|getwellnetwork caught|"
        r"request for quotation|vendor information)\b",
        summary,
        re.I,
    ):
        return True
    if re.match(r"^hello\s*inbox\b", summary, re.I):
        hello_subject = _hello_inbox_subject(summary)
        return not (hello_subject and len(hello_subject) >= 12 and _substantive(hello_subject))
    text = stripped or _strip_site_prefix(summary)
    return bool(MISLEADING_LOOP_SUMMARY_RE.match(text))


def _extract_comments_for_assessment(comments: str, *, max_chars: int = 6000) -> str:
    """Prefer early substantive comment blocks; deprioritize resolution-only notes."""
    if not comments:
        return ""
    blocks = [block.strip() for block in re.split(r"\n\n---\n\n", comments) if block.strip()]
    if not blocks:
        return clean_text(comments)[:max_chars]

    priority: list[str] = []
    secondary: list[str] = []
    for index, block in enumerate(blocks):
        if index > 0 and len(block) < 220 and RESOLUTION_COMMENT_RE.search(block):
            continue
        has_problem = any(pattern.search(block) for pattern in PROBLEM_PATTERNS)
        if has_problem or index == 0:
            priority.append(block)
        elif not RESOLUTION_COMMENT_RE.search(block[:350]):
            secondary.append(block)

    combined = "\n\n".join(priority + secondary)
    return clean_text(comments if not combined else combined)[:max_chars]


def _build_scoring_contexts(issue: dict[str, str], *, max_chars: int = 12000) -> ScoringContexts:
    """Build layered, weighted text from summary, description, and comments."""
    summary = issue.get("summary") or ""
    stripped = _strip_site_prefix(summary)
    hello_subject = _hello_inbox_subject(summary)
    description = clean_text(issue.get("description") or "")
    comments = _extract_comments_for_assessment(issue.get("comments") or "")
    body = "\n".join(part for part in (description, comments) if part)
    meta = " ".join([
        issue.get("labels") or "",
        issue.get("components") or "",
        issue.get("issue_type") or "",
    ])
    generic_summary = _is_generic_or_misleading_summary(summary, stripped)

    preliminary = "\n".join(part for part in (summary, hello_subject, description, comments, body) if part)
    problem = extract_problem_statement(issue, preliminary)

    if generic_summary and body:
        full_parts = [problem, problem, body, body, hello_subject, summary, meta]
    else:
        full_parts = [
            summary,
            stripped,
            hello_subject,
            problem,
            problem,
            description,
            description,
            comments,
            meta,
        ]
    enriched = "\n".join(part for part in (problem, problem, body, body, summary, stripped, hello_subject) if part)
    summary_ctx = "\n".join(part for part in (summary, stripped, stripped, hello_subject) if part)

    return ScoringContexts(
        summary=summary_ctx,
        body=body,
        problem=problem,
        hello_subject=hello_subject,
        full="\n".join(part for part in full_parts if part)[:max_chars],
        enriched=enriched[:max_chars],
        generic_summary=generic_summary,
    )


def full_context(issue: dict[str, str], *, max_chars: int = 12000) -> str:
    """Weighted full ticket text for assessment."""
    return _build_scoring_contexts(issue, max_chars=max_chars).full


def _substantive(sentence: str) -> bool:
    s = sentence.strip()
    if len(s) < 20:
        return False
    if BOILERPLATE_RE.search(s):
        return False
    if re.fullmatch(r"[\W\d]+", s):
        return False
    return True


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def extract_problem_statement(issue: dict[str, str], context: str) -> str:
    """Derive a one-line description of the actual issue from ticket content."""
    summary = (issue.get("summary") or "").strip()
    stripped = _strip_site_prefix(summary)
    description = clean_text(issue.get("description") or "")
    comments = _extract_comments_for_assessment(issue.get("comments") or "")

    for source in (description, comments, context):
        if not source:
            continue
        cleaned = clean_text(source)
        for pattern in PROBLEM_PATTERNS:
            match = pattern.search(cleaned)
            if match:
                candidate = re.sub(r"\s+", " ", match.group(1)).strip(" .")
                if _substantive(candidate):
                    return candidate[:240]

    for source in (description, comments):
        for sentence in _sentences(source):
            if _substantive(sentence):
                return sentence[:240]

    hello_subject = _hello_inbox_subject(summary)
    if hello_subject and _substantive(hello_subject):
        return hello_subject[:240]

    if stripped and _substantive(stripped) and not _is_generic_or_misleading_summary(summary, stripped):
        return stripped[:240]

    if stripped:
        return stripped[:240]
    return (summary or "Insufficient ticket detail for assessment")[:240]


def _score_pattern(
    contexts: ScoringContexts,
    pattern: str,
    weight: int,
    *,
    prefer_body: bool = False,
) -> tuple[int, list[str]] | None:
    """Score a pattern across layered contexts; body/problem matches rank higher."""
    best_score = 0
    evidence: list[str] = []
    layers = [
        (contexts.problem, 6),
        (contexts.body, 5 if prefer_body or contexts.generic_summary else 4),
        (contexts.hello_subject, 5),
        (contexts.summary, 3),
        (contexts.full, 0),
    ]
    seen_text: set[str] = set()
    for text, bonus in layers:
        if not text or text in seen_text:
            continue
        seen_text.add(text)
        match = re.search(pattern, text, re.I)
        if not match:
            continue
        score = weight + bonus
        if score > best_score:
            best_score = score
            evidence = [match.group(0).lower()]
    if best_score:
        return best_score, evidence
    return None


def score_themes(context: str, issue: dict[str, str]) -> tuple[str, int, list[str]]:
    """Score all theme rules; return best theme, score, and evidence phrases."""
    labels = _labels(issue)
    scores: dict[str, int] = {}
    evidence: dict[str, list[str]] = {}

    contexts = _build_scoring_contexts(issue)
    summary = issue.get("summary") or ""

    _CLOSURE_SUMMARY_RE = re.compile(
        r"\b(close.{0,12}loop|close account|close loop account|loop closure|"
        r"disable.{0,15}account|opt(?:ing)?\.?\s*out.{0,15}loop)\b",
        re.I,
    )
    closure_summary_match = bool(_CLOSURE_SUMMARY_RE.search(contexts.summary))

    optout_body_match = False
    for theme, pattern, weight in LOOP_OPTOUT_CLOSURE_THEMES:
        result = _score_pattern(contexts, pattern, weight, prefer_body=True)
        if not result:
            continue
        score, hits = result
        scores[theme] = scores.get(theme, 0) + score
        evidence.setdefault(theme, []).extend(hits)
        if theme == "Notification Opt-Out / Messaging Preferences":
            optout_body_match = True

    _GENERIC_ACCESS_RE = re.compile(
        r"\b(access to loop|loop account access|loop access)\b", re.I
    )
    _STRONG_LOGIN_RE = re.compile(
        r"\b(unable to (?:log|sign|access)|not able to (?:log|sign)|cannot (?:log|sign)|"
        r"can't (?:log|sign)|locked out|account locked|lockout|lock.?out|"
        r"too many.{0,20}(?:failed )?login|loop login page|login page)\b",
        re.I,
    )

    for theme, pattern, weight in LOOP_PROBLEM_THEMES:
        result = _score_pattern(contexts, pattern, weight, prefer_body=True)
        if not result:
            continue
        score, hits = result
        login_text = "\n".join(part for part in (contexts.problem, contexts.body, contexts.summary) if part)
        if theme == "Login / Access Failure" and closure_summary_match and not _STRONG_LOGIN_RE.search(contexts.summary):
            continue
        if (
            theme == "Login / Access Failure"
            and optout_body_match
            and _GENERIC_ACCESS_RE.search(hits[0])
            and not _STRONG_LOGIN_RE.search(login_text)
        ):
            continue
        scores[theme] = scores.get(theme, 0) + score
        evidence.setdefault(theme, []).extend(hits)

    for theme, pattern, weight in THEME_SCORES:
        result = _score_pattern(contexts, pattern, weight)
        if not result:
            continue
        score, hits = result
        login_text = "\n".join(part for part in (contexts.problem, contexts.body, contexts.summary) if part)
        if theme == "Login / Access Failure":
            if closure_summary_match and not _STRONG_LOGIN_RE.search(contexts.summary):
                continue
            if (
                optout_body_match
                and _GENERIC_ACCESS_RE.search(hits[0])
                and not _STRONG_LOGIN_RE.search(login_text)
            ):
                continue
        scores[theme] = scores.get(theme, 0) + score
        evidence.setdefault(theme, []).extend(hits)

    # Hello Inbox without monitoring labels: only use Monitoring theme if icinga/alert signals exist
    if re.search(r"hello\s*inbox", summary.lower()) and "monitoralert" not in labels:
        scores.pop("Monitoring / Alerts", None)
        evidence.pop("Monitoring / Alerts", None)

    stripped_summary = _strip_site_prefix(summary)
    if stripped_summary and not _is_generic_or_misleading_summary(summary, stripped_summary):
        for theme, pattern, weight in SUMMARY_TV_THEME_PATTERNS:
            match = re.search(pattern, stripped_summary, re.I)
            if match:
                scores[theme] = scores.get(theme, 0) + weight
                evidence.setdefault(theme, []).append(f"summary:{match.group(0).lower()}")

    if scores:
        best = max(scores, key=lambda k: scores[k])
        return best, scores[best], evidence.get(best, [])[:3]

    for label, theme in LABEL_THEMES.items():
        if label in labels:
            return theme, 10, [f"label:{label}"]

    issue_type = (issue.get("issue_type") or "").strip().lower()
    if issue_type in ISSUE_TYPE_THEMES:
        return ISSUE_TYPE_THEMES[issue_type], 8, [f"issue_type:{issue_type}"]

    return "Other Reported Issue", 0, []


def assess_issue(issue: dict[str, str]) -> IssueAssessment:
    """Analyze full ticket context and return theme + assessed issue statement."""
    context = full_context(issue)
    theme, score, signals = score_themes(context, issue)
    problem = extract_problem_statement(issue, context)
    confidence = min(100, 20 + score * 8)
    return IssueAssessment(
        theme=theme,
        assessed_issue=problem,
        evidence=signals,
        confidence=confidence,
    )


def categorize(issue: dict[str, str]) -> list[str]:
    """Return single assessed theme (compat with existing callers)."""
    return [assess_issue(issue).theme]


def primary_theme(issue: dict[str, str]) -> str:
    return assess_issue(issue).theme


# --- Trending issue normalization (mirrors leadership_dashboard.html) ---

GENERIC_THEMES = frozenset({
    "General Support",
    "Support / IT Help",
    "Support Tier 1",
    "Other / Uncategorized",
    "Other Reported Issue",
    "T2 Escalation",
    "Training / How-To",
    "Loop Inquiry / General Info",
})

VAGUE_THEME_BUCKETS = frozenset({
    "Other TV Issue",
    "Other Reported Issue",
    "TV / Entertainment",
    "Other / Uncategorized",
    "Other TV issues",
    *GENERIC_THEMES,
})

VAGUE_ISSUE_LABELS = frozenset({
    "Other TV issues",
    "Other reported issue",
})

NOISE_PATTERNS = [
    re.compile(r"^hello\s*inbox", re.I),
    re.compile(r"^icinga", re.I),
    re.compile(r"^wildfly alert", re.I),
    re.compile(r"^monitoring alert", re.I),
    re.compile(r"^getwellnetwork caught", re.I),
    re.compile(r"^request for quotation", re.I),
    re.compile(r"^vendor information", re.I),
    re.compile(r"we are pleased to inform you", re.I),
    re.compile(r"created from e-mail", re.I),
    re.compile(r"do not reply", re.I),
    re.compile(r"insufficient ticket detail", re.I),
]

THEME_LABEL_FALLBACK: dict[str, str] = {
    "Password Reset": "Password reset failures",
    "Account Activation": "Account activation issues",
    "New Account / Provisioning": "Account activation issues",
    "Login / Access Failure": "Login / access failures",
    "Credentials / Username Request": "Missing credentials",
    "TV No Signal / Black Screen": "TV no signal / black screen",
    "TV Power / Won't Turn On": "TV won't power on",
    "TV Audio / No Sound": "TV no sound",
    "TV Channels / Guide Issues": "TV channel / guide issues",
    "TV Remote / Pairing Issues": "TV remote / pairing",
    "Screen Mirroring / Casting": "Screen mirroring / casting",
    "Patient TV App / Procentric": "TV app / Procentric",
    "TV Frozen / Stuck": "TV frozen / stuck",
    "TV Down / Offline": "TV down / offline",
    "TV Unregister / Registration": "TV unregister / registration",
    "TV GWN Unavailable": "TV GWN unavailable",
    "TV Display / Menu Issues": "TV display / menu issues",
    "TV Internet / Connectivity": "TV internet / connectivity",
    "TV Hardware / Replacement": "TV hardware / replacement",
    "TV Education / Bypass": "TV education / bypass",
    "Pillow Speaker / Call Bell": "Pillow speaker / call bell",
    "Integration / Interface / HL7": "Integration / HL7 issues",
    "Monitoring / Alerts": "Monitoring / alert failures",
    "Network / Connectivity": "Network / connectivity issues",
    "Printing": "Printing issues",
    "Device Hardware": "Device hardware failures",
    "App / Software": "App / software errors",
    "Notification Opt-Out / Messaging Preferences": "Notification opt-out requests",
    "Account Closure / Deactivation": "Account closure requests",
    "Rounds+ / Application": "Rounds+ application issues",
    "Room Assignment / ADT": "Room assignment / ADT issues",
    "Patient Education / Content": "Patient education / content",
    "Phone": "Phone / call issues",
    "Configuration / Setup": "Configuration / setup requests",
    "Change Request": "Change requests",
    "T2 Escalation": "T2 escalations",
    "Training / How-To": "Training / how-to requests",
}

TV_SUBTHEME_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(no signal|no video feed|no picture|blank screen|black screen|no video)\b", re.I), "TV no signal / black screen"),
    (re.compile(r"\b(no display|only sound|display just sound)\b", re.I), "TV no signal / black screen"),
    (re.compile(r"\b(will not turn on|won.?t turn on|not turning on|will not power|won.?t power|not power|no power)\b", re.I), "TV won't power on"),
    (re.compile(r"\b(no audio|no sound|audio out|sound not working|volume not|not hearing.{0,20}audio|no volume|volume.{0,15}(?:not|no|won't|will not))\b", re.I), "TV no sound"),
    (re.compile(r"\b(tv channel|channel guide|no channels|guide not|channel issue|tv channels?|unable to watch|guest tv)\b", re.I), "TV channel / guide issues"),
    (re.compile(r"\b((?:tv|room|mobile)\s*remote|remote.{0,25}(?:tv|television|procentric|pair|sync|not working|not syncing))\b", re.I), "TV remote / pairing"),
    (re.compile(r"\b(screen mirror|screen mirroring|mirroring|casting|cast to|cast from)\b", re.I), "Screen mirroring / casting"),
    (re.compile(r"\b(frozen tv|tv frozen|frozen stv|stv frozen|tv stuck)\b", re.I), "TV frozen / stuck"),
    (re.compile(r"\b(?:(?:tv|television|\bstv\b)\s+(?:is|was|has been|keeps getting|got)\s+(?:frozen|stuck)|(?:stuck|frozen)\s+on)\b", re.I), "TV frozen / stuck"),
    (re.compile(r"\b(?:(?:tv|television|home)\s+(?:screen|icon|logo)\s+(?:is\s+)?(?:frozen|stuck|not loading|will not load))\b", re.I), "TV frozen / stuck"),
    (re.compile(r"\b(?:surf the web|web browser).{0,40}(?:frozen|stuck|not load|will not load|loading screen)\b", re.I), "TV frozen / stuck"),
    (re.compile(r"\b(?:loading screen|getwell one moment).{0,30}(?:frozen|stuck|will not load|not load)\b", re.I), "TV frozen / stuck"),
    (re.compile(r"\b(?:tv|television|\bstv\b).{0,25}(?:locked up|not responding)\b", re.I), "TV frozen / stuck"),
    (re.compile(r"\b(tv down|stv down|down tv|down stv|television down|tv offline|stv offline|widespread tv)\b", re.I), "TV down / offline"),
    (re.compile(r"\b(unregister|registration|register (?:stv|tv|device)|wrong button during regist)\b", re.I), "TV unregister / registration"),
    (re.compile(r"\b(gwn unavailable|getwell unavailable|gwn application is not|gw unavailable|getwell down)\b", re.I), "TV GWN unavailable"),
    (re.compile(r"\b(not connecting to gwn|will not connect to get well|connect to get well)\b", re.I), "TV GWN unavailable"),
    (re.compile(r"\b(not displaying|displayed location|movie poster)\b", re.I), "TV display / menu issues"),
    (re.compile(r"\b(?:tv|television|\bstv\b|patient room|get well).{0,40}\b(menu|error message)\b|\b(menu|error message)\b.{0,40}(?:tv|television|\bstv\b|patient room)\b", re.I), "TV display / menu issues"),
    (re.compile(r"\b(cannot connect to internet|offline and cannot connect|not connect to internet)\b", re.I), "TV internet / connectivity"),
    (re.compile(r"\b(replacing the television|parts for a get well tv|parts for|new tv|new television|needs replaced)\b", re.I), "TV hardware / replacement"),
    (re.compile(r"\b(request bypass|bypass education|intro video will not|education video|mandatory education)\b", re.I), "TV education / bypass"),
    (re.compile(r"\b(procentric|patient room tv app|tv app|get well tv app|careboard tv|get well tv)\b", re.I), "TV app / Procentric"),
]

TV_SUBTHEME_THEMES = frozenset({
    "TV No Signal / Black Screen",
    "TV Power / Won't Turn On",
    "TV Audio / No Sound",
    "TV Channels / Guide Issues",
    "TV Remote / Pairing Issues",
    "Screen Mirroring / Casting",
    "Patient TV App / Procentric",
    "TV Frozen / Stuck",
    "TV Down / Offline",
    "TV Unregister / Registration",
    "TV GWN Unavailable",
    "TV Display / Menu Issues",
    "TV Internet / Connectivity",
    "TV Hardware / Replacement",
    "TV Education / Bypass",
    "Other TV Issue",
    "TV / Entertainment",
})

ASSESSED_LABEL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:did not|didn't|not|never)\s+(?:send|receive|get|arrive).*(?:password|reset).*(?:email|link)|forgot password option did not send|password reset email not", re.I), "Password reset email not received"),
    (re.compile(r"(?:did not|didn't|not|never)\s+(?:send|receive|get|arrive).*(?:activation|activate).*(?:email|link)", re.I), "Activation email not received"),
    (re.compile(r"\bforgot password\b", re.I), "Forgot password"),
    (re.compile(r"\bpassword reset\b|\breset password\b|\breset link\b|\btemporary password\b", re.I), "Password reset failures"),
    (re.compile(r"\bactivation\b|\bactivate\b|\bactivating\b|new loop account|provisioning", re.I), "Account activation issues"),
    (re.compile(r"\blocked out\b|\baccount locked\b|\blockout\b|\block.?out\b|\btoo many.{0,20}(?:failed )?login", re.I), "Account lockouts"),
    (re.compile(r"\baccess to loop\b|\bcannot log|\bcan.?t log|\bunable to log|\bnot able to log|\bunable to sign|\blogin fail|\bsign.?in to loop", re.I), "Login / access failures"),
    (re.compile(r"\busername\s*/?\s*password\b|\bcredentials\b|\bloop credentials\b|\bdon.?t know.{0,20}(password|credentials|username)", re.I), "Missing credentials"),
    *TV_SUBTHEME_PATTERNS,
    (re.compile(r"\b(pillow speaker|call bell|callbell|nurse call|bedside control|handset|pillowspeaker)", re.I), "Pillow speaker / call bell"),
    (re.compile(r"\b(hl7|adt feed|rhapsody|interface down|adt message|wrong patient name|patient name.{0,30}showing)", re.I), "Integration / HL7 issues"),
    (re.compile(r"\b(icinga|monitoralert|sysintegration|wildfly|heap space|kafka queue|jboss|critical alert|warning alert)", re.I), "Monitoring / alert failures"),
    (re.compile(r"\b(wifi|wi-fi|vlan|firewall|\bvpn\b|dns|network outage|no connectivity|site-wide disconnect|power outage)", re.I), "Network / connectivity issues"),
    (re.compile(r"\b(printer|printing)\b", re.I), "Printing issues"),
    (re.compile(r"\b(tablet|ipad|instapower|battery|charger|hardware replacement|keyboard pairing|device down|device offline|not powering)", re.I), "Device hardware failures"),
    (re.compile(r"\b(software defect|application error|crash|exception|stack trace|navtool|pixelated|homescreen|home screen)", re.I), "App / software errors"),
    (re.compile(r"\b(opt(?:ing)?\.?\s*out|unsubscribe|stop (?:receiving|getting).{0,25}(?:notifications?|messages?|texts?|sms|loop))", re.I), "Notification opt-out requests"),
    (re.compile(r"\b(close.{0,12}loop|close account|loop closure|delete.{0,15}loop|deactivate.{0,20}account)", re.I), "Account closure requests"),
    (re.compile(r"\b(rounds\+|\brounds plus\b|\brounds system\b)", re.I), "Rounds+ application issues"),
    (re.compile(r"\b(room assignment|bed swap|patient move|census|occupancy|adt mismatch)", re.I), "Room assignment / ADT issues"),
    (re.compile(r"\b(patient education|care plan|discharge survey|orientation video|welcome video|education video|meal order)", re.I), "Patient education / content"),
    (re.compile(r"\b(contact method.?phone|phone call|voip|call quality|dial tone|wrong number|voicemail|fax)", re.I), "Phone / call issues"),
    (re.compile(r"\b(provision|provisioning|deploy|install|mapping|template|configuration change|bedlist|user access|new user|grant access)", re.I), "Configuration / setup requests"),
    (re.compile(r"\b(change request|changemgmt|content change|tile change)", re.I), "Change requests"),
    (re.compile(r"\b(escalat|tier 2|t2 support|msosupportt2)", re.I), "T2 escalations"),
    (re.compile(r"\b(training request|how to|walkthrough|instruction guide)", re.I), "Training / how-to requests"),
]


def _strip_site_prefix_summary(summary: str) -> str:
    text = re.sub(r"^[A-Z0-9-]+:\s*", "", (summary or "").strip(), flags=re.I)
    text = re.sub(
        r"^(?:sign into|log into|access to)\s+loop account\s+[A-Z0-9-]+:\s*",
        "",
        text,
        flags=re.I,
    )
    return text.strip()


def is_noise_text(text: str) -> bool:
    if not text or len(text) < 12:
        return True
    return any(pattern.search(text) for pattern in NOISE_PATTERNS)


def match_tv_subtheme_label(text: str) -> str | None:
    """Return a TV sub-theme label only when text matches a sub-theme pattern."""
    lower = (text or "").lower()
    for pattern, label in TV_SUBTHEME_PATTERNS:
        if pattern.search(lower):
            return label
    return None


def resolve_tv_subtheme_label(text: str, theme: str) -> str | None:
    label = match_tv_subtheme_label(text)
    if label:
        return label
    fallback = THEME_LABEL_FALLBACK.get(theme)
    if fallback and fallback not in VAGUE_THEME_BUCKETS:
        return fallback
    return None


def tv_summary_label(issue: dict[str, str]) -> str | None:
    """Use normalized summary (or assessed text) as a specific TV bar label."""
    for source in (issue.get("summary") or "", issue.get("assessed_issue") or ""):
        cleaned = re.sub(r"\s+", " ", _strip_site_prefix_summary(source)).strip()
        if not cleaned or len(cleaned) < 8 or is_noise_text(cleaned):
            continue
        if len(cleaned) > 60:
            cleaned = re.sub(r"\s+\S*$", "…", cleaned[:57])
        return cleaned[0].upper() + cleaned[1:]
    return None


def normalize_assessed_label(
    text: str,
    theme: str = "",
    *,
    summary: str = "",
    body: str = "",
) -> str | None:
    """Map assessed issue text + theme to a dashboard-normalized label."""
    cleaned = re.sub(r"\s+", " ", _strip_site_prefix_summary(text)).strip()
    if not cleaned and theme in TV_SUBTHEME_THEMES:
        fallback = THEME_LABEL_FALLBACK.get(theme)
        if fallback and fallback not in VAGUE_THEME_BUCKETS:
            return fallback
    if not cleaned:
        return THEME_LABEL_FALLBACK.get(theme)

    lower = cleaned.lower()
    if theme in TV_SUBTHEME_THEMES:
        tv_label = match_tv_subtheme_label(lower)
        if tv_label:
            return tv_label
        for source in (
            re.sub(r"\s+", " ", _strip_site_prefix_summary(summary)).strip(),
            re.sub(r"\s+", " ", clean_text(body)).strip()[:500],
        ):
            if source:
                source_label = match_tv_subtheme_label(source)
                if source_label:
                    return source_label

    for pattern, label in ASSESSED_LABEL_PATTERNS:
        if pattern.search(lower):
            return label

    if theme in THEME_LABEL_FALLBACK:
        fallback = THEME_LABEL_FALLBACK[theme]
        if fallback not in VAGUE_THEME_BUCKETS:
            return fallback
    if theme in GENERIC_THEMES:
        return None
    if theme and theme != "General Support":
        return theme
    if len(cleaned) > 60:
        short = re.sub(r"\s+\S*$", "…", cleaned[:57])
        return short[0].upper() + short[1:] if short else None
    return cleaned[0].upper() + cleaned[1:]


@dataclass
class TrendingIssue:
    name: str
    count: int
    theme: str = ""
    pct: float = 0.0


def compute_trending_issues(
    issues: list[dict[str, str]],
    *,
    min_count: int = 2,
    limit: int = 20,
) -> list[TrendingIssue]:
    """Group tickets by normalized assessed labels (matches dashboard JS)."""
    counts: Counter[str] = Counter()
    themes_by_label: dict[str, str] = {}

    for issue in issues:
        raw = (issue.get("assessed_issue") or "").strip()
        if not raw:
            assessment = assess_issue(issue)
            raw = assessment.assessed_issue
        if not raw or is_noise_text(raw):
            continue
        theme = issue.get("theme") or ""
        if not theme:
            theme = assess_issue(issue).theme
        body = "\n".join(
            part for part in (
                issue.get("description") or "",
                _extract_comments_for_assessment(issue.get("comments") or "", max_chars=1500),
            )
            if part
        )
        label = normalize_assessed_label(
            raw,
            theme,
            summary=issue.get("summary") or "",
            body=body,
        )
        if not label or label in VAGUE_THEME_BUCKETS:
            if theme in TV_SUBTHEME_THEMES:
                label = tv_summary_label(issue)
            if not label or label in VAGUE_THEME_BUCKETS:
                continue
        counts[label] += 1
        themes_by_label.setdefault(label, theme)

    total = len(issues) or 1
    ranked = [
        (label, count)
        for label, count in counts.most_common()
        if count >= min_count
    ][:limit]
    return [
        TrendingIssue(
            name=label,
            count=count,
            theme=themes_by_label.get(label, ""),
            pct=round(100 * count / total, 1),
        )
        for label, count in ranked
    ]


def summarize_normalized_themes(
    issues: list[dict[str, str]],
    *,
    limit: int = 4,
) -> list[tuple[str, int]]:
    """Top specific issue types for executive summaries."""
    trending = compute_trending_issues(issues, min_count=2, limit=limit + 8)
    if trending:
        specific = [
            (item.name, item.count)
            for item in trending
            if item.name not in VAGUE_ISSUE_LABELS
        ]
        if specific:
            return specific[:limit]

    counts: Counter[str] = Counter()
    for issue in issues:
        theme = issue.get("theme") or assess_issue(issue).theme
        label = THEME_LABEL_FALLBACK.get(theme, theme)
        if not label or label in VAGUE_THEME_BUCKETS or label in VAGUE_ISSUE_LABELS:
            continue
        counts[label] += 1
    return counts.most_common(limit)
