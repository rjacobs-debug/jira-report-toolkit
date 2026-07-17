"""Read the Product Name value stored on each Jira ticket."""

from __future__ import annotations

from typing import Any

# Jira custom field: "Product Name"
PRODUCT_FIELD_ID = "customfield_21101"
UNASSIGNED = "Unassigned"


def custom_field_value(value: Any) -> str:
    """Normalize Jira custom field payloads to a display string."""
    if value is None:
        return ""
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, dict):
                part = (item.get("value") or item.get("name") or "").strip()
            else:
                part = str(item).strip()
            if part:
                parts.append(part)
        return ", ".join(parts)
    if isinstance(value, dict):
        return (value.get("value") or value.get("name") or "").strip()
    text = str(value).strip()
    return "" if text.lower() == "none" else text


def ticket_product(issue: dict[str, str]) -> str:
    """Return the ticket's Product Name, or Unassigned when not set."""
    raw = issue.get("product") or issue.get("product_name") or ""
    text = raw.strip() if isinstance(raw, str) else custom_field_value(raw)
    if not text or text.lower() == "unassigned":
        return UNASSIGNED
    return text
