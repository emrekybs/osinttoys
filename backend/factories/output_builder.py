"""Helpers that build the positional OSINTToys output list.

The frontend reads results by position, so every module MUST return::

    [ {"module"}, {"param"}, {"validation"}, {"raw"},
      {"graphic"}, {"profile"}, {"timeline"}, ({"tasks"}) ]

``build_total`` enforces that order for the extended modules.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from dateutil.parser import parse as parse_date
from factories.fontcheat import search_icon_5


def event_date(value: Any) -> Any:
    """One sortable spelling: ``2016-04-21`` or ``2016-04-21 08:58:00`` (UTC).

    Sources write "June 28, 2009" or "Thu, 22 Sep 2011 06:52:46 +0000"; the
    timeline page sorts plain text. Years, months and anything that is not
    clearly a full date stay as they are.
    """
    text = re.sub(r"\s*@\s*", " ", str(value or "").strip())
    if re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", text):
        return value
    if not re.search(r"\d{4}", text) or len(text) < 9 or text.isdigit():
        return value
    try:
        # two defaults: a part the text does not give differs between them
        one = parse_date(text, default=datetime(2000, 1, 1))
        two = parse_date(text, default=datetime(2001, 2, 2, 1, 1))
    except (ValueError, OverflowError, TypeError):
        return value
    if one.date() != two.date():
        return value
    if one.time() != two.time():
        return one.strftime("%Y-%m-%d")
    if one.tzinfo:
        one = one.astimezone(UTC)
    # midnight sharp is how sources write "no time of day"
    midnight = not (one.hour or one.minute or one.second)
    return one.strftime("%Y-%m-%d" if midnight else "%Y-%m-%d %H:%M:%S")


def tidy_timeline(total: Any) -> None:
    """Rewrite the event dates of a finished module output in place."""
    for part in total if isinstance(total, list) else []:
        events = part.get("timeline") if isinstance(part, dict) else None
        for event in events if isinstance(events, list) else []:
            if isinstance(event, dict) and isinstance(event.get("date"), str):
                event["date"] = event_date(event["date"])


def build_total(
    *,
    module: str,
    param: str,
    validation: str,
    raw: Any,
    graphic: list,
    profile: list,
    timeline: list,
    tasks: list | None = None,
) -> list[dict[str, Any]]:
    total: list[dict[str, Any]] = [
        {"module": module},
        {"param": param},
        {"validation": validation},
        {"raw": raw},
        {"graphic": graphic},
        {"profile": profile},
        {"timeline": timeline},
    ]
    if tasks:
        total.append({"tasks": tasks})
    return total


def root_node(name: str, title: str, icon: str, subtitle: str = "") -> dict[str, Any]:
    return {
        "name-node": name,
        "title": title,
        "subtitle": subtitle,
        "icon": icon,
        "link": name,
    }


def site_icon(site: str, default: str = "fas fa-dot-circle") -> str:
    """Font Awesome icon for a site name (brand icon when one exists)."""
    try:
        candidate = str(site).lower().split(".")[0].replace(" ", "")
        icon = search_icon_5(candidate)
        if icon:
            return icon
    except Exception:
        pass
    return default
