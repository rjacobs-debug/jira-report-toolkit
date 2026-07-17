"""Load BiWeekly Support Brief report profiles."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jira_report.config import DEFAULT_JIRA_URL, DEFAULT_OUTPUT_DIR, TOOLKIT_ROOT
from jira_report.report_profile import REPORTS_DIR, SourceSpec

BRIEF_REPORT_TYPE = "brief"


@dataclass
class ServicingMetric:
    label: str
    value: str
    delta: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ServicingMetric:
        return cls(
            label=data.get("label", ""),
            value=str(data.get("value", "")),
            delta=str(data.get("delta", "")),
        )


@dataclass
class HeadlinerSpec:
    tickets: list[str] = field(default_factory=list)
    clients: str = ""
    product: str = ""
    title: str = ""
    summary: str = ""
    reported_concern: str = ""
    confirmed_driver: str = ""
    remediation: str = ""
    current_state: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HeadlinerSpec:
        snapshot = data.get("snapshot") or {}
        tickets = data.get("tickets") or data.get("ticket_refs") or []
        if isinstance(tickets, str):
            tickets = [t.strip() for t in tickets.split(",") if t.strip()]
        return cls(
            tickets=list(tickets),
            clients=data.get("clients") or data.get("impacted_clients") or "",
            product=data.get("product", ""),
            title=data.get("title", ""),
            summary=data.get("summary") or data.get("narrative") or "",
            reported_concern=snapshot.get("reported_concern", data.get("reported_concern", "")),
            confirmed_driver=snapshot.get("confirmed_driver", data.get("confirmed_driver", "")),
            remediation=snapshot.get("remediation", data.get("remediation", "")),
            current_state=snapshot.get("current_state", data.get("current_state", "")),
        )


@dataclass
class BriefSourceSpec(SourceSpec):
    role: str = "general"
    metric_key: str = ""
    metric_label: str = ""
    account_code: str = ""
    account_label: str = ""
    prior_volume: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BriefSourceSpec:
        base = SourceSpec.from_dict(data)
        return cls(
            id=base.id,
            type=base.type,
            title=base.title,
            description=base.description,
            jql=base.jql,
            path=base.path,
            jira_url=base.jira_url,
            include_comments=base.include_comments,
            include_index=base.include_index,
            include_appendix=base.include_appendix,
            max_table_rows=base.max_table_rows,
            analyze_as=base.analyze_as,
            role=data.get("role", "general"),
            metric_key=data.get("metric_key", ""),
            metric_label=data.get("metric_label", ""),
            account_code=data.get("account_code", ""),
            account_label=data.get("account_label", ""),
            prior_volume=data.get("prior_volume"),
        )


@dataclass
class BriefProfile:
    name: str
    slug: str
    title: str
    period_start: str = ""
    period_end: str = ""
    period_label: str = ""
    account_label: str = ""
    description: str = ""
    sources: list[BriefSourceSpec] = field(default_factory=list)
    prior_period: dict[str, int | float] = field(default_factory=dict)
    servicing_metrics: list[ServicingMetric] = field(default_factory=list)
    servicing_snapshot: str = ""
    include_servicing: bool = False
    headliners_manual: list[HeadlinerSpec] = field(default_factory=list)
    max_auto_headliners: int = 3
    max_red_accounts: int = 6

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, path: Path | None = None) -> BriefProfile:
        slug = data.get("slug") or (path.stem if path else "support-brief")
        sources = [BriefSourceSpec.from_dict(item) for item in data.get("sources", [])]
        servicing = data.get("servicing") or {}
        servicing_metrics = [
            ServicingMetric.from_dict(item)
            for item in servicing.get("metrics", data.get("servicing_metrics", []))
        ]
        headliners = [
            HeadlinerSpec.from_dict(item)
            for item in data.get("headliners_manual", data.get("headliners", []))
        ]
        return cls(
            name=data.get("name", slug),
            slug=slug,
            title=data.get("title", "Biweekly Support Brief"),
            period_start=data.get("period_start", ""),
            period_end=data.get("period_end", ""),
            period_label=data.get("period_label", ""),
            account_label=data.get("account_label", "Support Leadership"),
            description=data.get("description", ""),
            sources=sources,
            prior_period={k: v for k, v in (data.get("prior_period") or {}).items()},
            servicing_metrics=servicing_metrics,
            servicing_snapshot=servicing.get("snapshot", data.get("servicing_snapshot", "")),
            include_servicing=bool(servicing.get("enabled", data.get("include_servicing", False))),
            headliners_manual=headliners,
            max_auto_headliners=int(data.get("max_auto_headliners", 3)),
            max_red_accounts=int(data.get("max_red_accounts", 6)),
        )

    def output_dir(self, base: Path | None = None) -> Path:
        root = base or DEFAULT_OUTPUT_DIR
        return root / self.slug

    def period_display(self) -> str:
        if self.period_label:
            return self.period_label
        if self.period_start and self.period_end:
            return f"{self.period_start} - {self.period_end}"
        return "Current Period"


def is_brief_profile(path: Path) -> bool:
    if not path.exists():
        return False
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    return data.get("report_type") == BRIEF_REPORT_TYPE


def list_briefs() -> list[BriefProfile]:
    profiles: list[BriefProfile] = []
    if not REPORTS_DIR.exists():
        return profiles
    for path in sorted(REPORTS_DIR.glob("*.json")):
        if path.name.startswith("_"):
            continue
        if is_brief_profile(path):
            profiles.append(load_brief(path.stem))
    return profiles


def load_brief(slug: str) -> BriefProfile:
    path = REPORTS_DIR / f"{slug}.json"
    if not path.exists():
        briefs = [p.stem for p in REPORTS_DIR.glob("*.json") if is_brief_profile(p)]
        raise FileNotFoundError(
            f"Brief profile '{slug}' not found.\n"
            f"Available briefs: {', '.join(briefs) or '(none)'}\n"
            f"Create one from reports/_brief-template.json"
        )
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    if data.get("report_type") != BRIEF_REPORT_TYPE:
        raise ValueError(
            f"Report '{slug}' is not a brief profile (missing report_type: brief).\n"
            f"Use ./run build {slug} for standard combined reports."
        )
    return BriefProfile.from_dict(data, path=path)


def load_profile_or_brief(slug: str) -> tuple[str, Any]:
    path = REPORTS_DIR / f"{slug}.json"
    if is_brief_profile(path):
        return "brief", load_brief(slug)
    return "composite", load_report(slug)
