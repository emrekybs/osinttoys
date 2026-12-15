"""Breach and infostealer details, read from the raw module results.

``leaks`` (XposedOrNot) and ``hudsonrock`` return far more than "found":
which breach, when, how many records, what was exposed, which computer was
infected.  These helpers turn that into flat rows for the cross analysis, the
reports and the terminal.
"""

from __future__ import annotations

import re
from typing import Any

# exposed data that lets somebody into an account or impersonate its owner
_SENSITIVE = re.compile(
    r"password|credit card|bank|security question|social security|passport"
    r"|government|auth token|pins?\b",
    re.I,
)


def _raw(result: Any) -> Any:
    for item in result if isinstance(result, list) else []:
        if isinstance(item, dict) and "raw" in item:
            return item["raw"]
    return None


def _int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _known(value: Any) -> str:
    """Empty for "Not Found", "Unknown" and fully masked values."""
    text = str(value or "").strip()
    if text.lower() in ("not found", "unknown", "n/a", "none") or not text.strip("*."):
        return ""
    return text


def is_sensitive(data: str) -> bool:
    return bool(_SENSITIVE.search(data))


def breaches(collected: dict[tuple[str, str], list]) -> list[dict]:
    """One row per breach, newest first; selectors seen in it are merged."""
    rows: dict[str, dict] = {}

    def add(name: str, selector: str, source: str, **extra: Any) -> None:
        row = rows.setdefault(
            re.sub(r"[^a-z0-9]+", "", name.lower()) or name,
            {
                "name": name,
                "date": "",
                "records": 0,
                "data": [],
                "industry": "",
                "selectors": [],
                "sources": [],
            },
        )
        for key, value in extra.items():
            if value and not row[key]:
                row[key] = value
        for key, value in (("selectors", selector), ("sources", source)):
            if value not in row[key]:
                row[key].append(value)

    for (module, param), result in sorted(collected.items()):
        raw = _raw(result)
        if not isinstance(raw, dict):
            continue
        if module == "leaks":
            found = (raw.get("ExposedBreaches") or {}).get("breaches_details") or []
            for b in found:
                if isinstance(b, dict) and b.get("breach"):
                    data = str(b.get("xposed_data") or "")
                    add(
                        str(b["breach"]),
                        param,
                        module,
                        date=str(b.get("xposed_date") or ""),
                        records=_int(b.get("xposed_records")),
                        data=[d.strip() for d in data.split(";") if d.strip()],
                        industry=str(b.get("industry") or ""),
                    )
        elif module == "leaklookup" and isinstance(raw.get("message"), dict):
            for name in raw["message"]:
                add(str(name), param, module)
    return sorted(rows.values(), key=lambda r: (r["date"], r["records"]), reverse=True)


def stealers(collected: dict[tuple[str, str], list]) -> list[dict]:
    """Computers infected by an infostealer that held the target's logins."""
    rows: dict[tuple, dict] = {}
    for (module, param), result in sorted(collected.items()):
        raw = _raw(result)
        if module != "hudsonrock" or not isinstance(raw, dict):
            continue
        for query in raw.get("queries") or []:
            response = query.get("response") if isinstance(query, dict) else None
            for s in (response or {}).get("stealers") or []:
                if not isinstance(s, dict):
                    continue
                row = {
                    "date": str(s.get("date_compromised") or "")[:10],
                    "computer": _known(s.get("computer_name")),
                    "system": _known(s.get("operating_system")),
                    "ip": _known(s.get("ip")),
                    "services": _int(s.get("total_user_services"))
                    + _int(s.get("total_corporate_services")),
                    "selector": str(query.get("value") or param),
                }
                rows.setdefault((row["date"], row["computer"], row["ip"]), row)
    return sorted(rows.values(), key=lambda r: r["date"], reverse=True)


def recovery_hints(collected: dict[tuple[str, str], list]) -> list[dict]:
    """Masked phone / backup e-mail that sites show on their reset page."""
    rows = []
    for (module, param), result in sorted(collected.items()):
        raw = _raw(result)
        if module != "emailreg" or not isinstance(raw, dict):
            continue
        for site in raw.get("sites") or []:
            for key, label in (
                ("recovery_phone", "phone"),
                ("recovery_email", "e-mail"),
            ):
                if isinstance(site, dict) and site.get(key):
                    rows.append(
                        {
                            "site": str(site.get("site") or ""),
                            "kind": label,
                            "value": str(site[key]),
                            "selector": param,
                        }
                    )
    return rows


def summary(breach_rows: list[dict], stealer_rows: list[dict]) -> dict:
    """The figures worth reading first."""
    with_password = [
        b for b in breach_rows if any("password" in d.lower() for d in b["data"])
    ]
    years = sorted(b["date"][:4] for b in breach_rows if b["date"][:4].isdigit())
    return {
        "breaches": len(breach_rows),
        "with_passwords": len(with_password),
        "first_year": years[0] if years else "",
        "last_year": years[-1] if years else "",
        "infected_computers": len(stealer_rows),
        "last_infection": stealer_rows[0]["date"] if stealer_rows else "",
    }
