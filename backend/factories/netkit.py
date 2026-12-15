"""Shared helpers for the domain and IP modules.

Selector tests (is this a domain? an address?), WHOIS over port 43 for the
registries without RDAP (.tr, .io …) and a page fetch that refuses to leave the
public internet: a name that resolves to a private address is never opened.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from concurrent.futures import Future
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

logger = logging.getLogger(__name__)
TIMEOUT = 20
DOMAIN_RE = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)+"
    r"(?:[a-z]{2,24}|xn--[a-z0-9-]{2,59})$"
)
# "john.doe" is a handle, "acme.com" a domain: the ending has to be a real one.
# Two letters = country code; the longer ones in use are listed. The web UI
# carries the same list (tools/ui_build/osinttoys.js), a test compares them.
GENERIC_TLDS = frozenset(
    """com org net edu gov mil int info biz name pro aero coop museum mobi asia
    tel jobs cat travel post app dev page blog cloud online site website store
    shop tech xyz club live news media agency digital design studio group
    company solutions services systems network email link space world today
    life team zone guru expert academy school university college institute
    foundation ngo ong church community social chat games game play fun art
    photo photos photography video film music band fashion style beauty health
    healthcare care clinic dental doctor hospital pharmacy fitness yoga sport
    football golf run bike car cars auto taxi flights hotel hotels holiday
    tours travel vacations restaurant cafe coffee pizza bar pub beer wine
    food recipes kitchen house homes properties estate land city london paris
    berlin istanbul ist amsterdam tokyo nyc vegas moscow bank finance financial
    money cash credit loan loans insurance capital fund ventures partners
    holdings investments trading market markets consulting marketing legal law
    lawyer attorney accountant tax engineering energy solar industries
    construction build builders repair tools supply equipment parts software
    computer computers hosting host domains security systems codes directory
    support help center international global earth green organic bio science
    technology academy training courses wiki press report review reviews
    exchange deals sale discount gift gifts luxury gold diamonds jewelry
    one top vip win best cool icu click buzz monster cyou lol rocks ninja
    works work careers management enterprises limited ltd llc inc gmbh llp
    foo bar zip mov onion arpa google amazon apple microsoft""".split()
)


def is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return False
    return True


def is_public_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return False
    return ip.is_global and not ip.is_multicast


def host_of(value: str) -> str:
    """``https://Acme.com:8443/`` -> ``acme.com`` (anything else unchanged)."""
    v = str(value or "").strip()
    if re.match(r"^https?://", v, re.I):
        try:
            v = urlparse(v).hostname or v
        except ValueError:
            return v
    return v.rstrip("./").lower()


def is_domain(value: str) -> bool:
    v = str(value or "").strip()
    if re.match(r"^https?://[^/?#]+/?$", v, re.I):
        v = host_of(v)
    v = v.lower()
    if "://" in v or not DOMAIN_RE.match(v) or is_ip(v):
        return False
    tld = v.rsplit(".", 1)[1]
    return len(tld) == 2 or tld.startswith("xn--") or tld in GENERIC_TLDS


_SECOND_LEVEL = {
    "com", "co", "org", "net", "gov", "edu", "ac", "gen", "biz", "bel", "k12",
    "web", "av", "dr", "pol", "tsk", "info", "name", "tv", "or", "ne", "go",
    "gob", "gouv", "gv", "mil", "nom", "school", "sch", "ltd", "plc", "me",
}  # fmt: skip


def apex(domain: str) -> str:
    """Registrable part: ``mail.acme.com.tr`` -> ``acme.com.tr``."""
    labels = domain.lower().strip(".").split(".")
    keep = 2
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        keep = 3
    return ".".join(labels[-keep:])


def day(value: Any) -> str:
    """``1998-Sep-21`` / ``2015-03-01T10:00:00Z`` -> ``YYYY-MM-DD`` ('' if not a date)."""
    v = str(value or "").strip().rstrip(".")
    m = re.match(r"(\d{4})[-/.](\d{2})[-/.](\d{2})", v)
    if m:
        return "-".join(m.groups())
    for fmt in ("%Y-%b-%d", "%d-%b-%Y", "%d.%m.%Y", "%d/%m/%Y", "%Y%m%d", "%d %B %Y"):
        try:
            return datetime.strptime(v[:20].strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


def days_from_now(value: str) -> int | None:
    try:
        when = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return None
    return (when - datetime.now(UTC)).days


HIDDEN = re.compile(
    r"redacted|privacy|proxy|withheld|hidden upon|not disclosed|data protected|"
    r"gdpr|non-public|contact domain holder|whoisguard",
    re.I,
)


# ---------------------------------------------------------------------------
# WHOIS (port 43)
# ---------------------------------------------------------------------------
def _ask(server: str, query: str) -> str:
    with socket.create_connection((server, 43), timeout=10) as s:
        s.settimeout(10)
        s.sendall(f"{query}\r\n".encode())
        chunks = b""
        while len(chunks) < 200_000:
            part = s.recv(8192)
            if not part:
                break
            chunks += part
    return chunks.decode("utf-8", "replace")


def parse_whois(text: str) -> dict:
    """The few fields every registry prints, whatever it calls them."""
    out = {"registrar": "", "org": "", "country": "", "events": {}, "ns": []}

    def find(rx: str) -> str:
        m = re.search(rx, text, re.I | re.M)
        return m.group(1).strip() if m else ""

    created = find(
        r"^\W*(?:creat(?:ed|ion)[^:]*|registered(?: on)?|registration (?:time|date))\.*\s*:\s*(.+)$"
    )
    expires = find(
        r"^\W*(?:registry |registrar )?(?:expir|paid-till|renewal)[^:]*:\s*(.+)$"
    )
    if day(created):
        out["events"]["registration"] = day(created)
    if day(expires):
        out["events"]["expiration"] = day(expires)
    registrar = find(r"^\W*registrar(?: name)?\s*:[ \t]*(\S.*)$") or find(
        r"\*\* Registrar:(?:.|\n)*?Organization Name\s*:\s*(.+)$"
    )
    org = find(
        r"^\W*(?:registrant (?:organi[sz]ation|name)|registrant|organi[sz]ation|org|owner)\s*:[ \t]*(\S.*)$"
    ) or find(r"\*\* Registrant:\s*\n\s*(.+)$")
    country = find(r"^\W*(?:registrant )?country(?: code)?\s*:[ \t]*(\S.*)$")
    out["registrar"] = "" if HIDDEN.search(registrar) else registrar
    out["org"] = "" if HIDDEN.search(org) else org
    out["country"] = "" if HIDDEN.search(country) else country
    return out


def whois(domain: str) -> dict:
    """WHOIS record of a domain, {} when the registry gives nothing."""
    try:
        referral = _ask("whois.iana.org", domain.rsplit(".", 1)[1])
        m = re.search(r"^(?:refer|whois):\s*(\S+)", referral, re.I | re.M)
        if not m:
            return {}
        rec = parse_whois(_ask(m.group(1), domain))
    except (OSError, IndexError):
        return {}
    return rec if rec["events"] or rec["registrar"] or rec["org"] else {}


def settled(job: Future, default: Any) -> Any:
    """Result of one source; a surprise in its answer never sinks the rest."""
    try:
        return job.result()
    except Exception as exc:
        logger.warning(f"source failed: {exc!r}")
        return default


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def get_json(url: str, timeout: float = TIMEOUT, **kw: Any) -> Any:
    """Parsed JSON of a 200 answer, else None. One dead source is no error."""
    try:
        r = requests.get(url, timeout=timeout, **kw)
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def resolves_publicly(host: str) -> bool:
    try:
        found = {i[4][0] for i in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError):
        return False
    return bool(found) and all(is_public_ip(a.split("%")[0]) for a in found)


def fetch_page(url: str, limit: int = 1_500_000) -> dict | None:
    """One ordinary page view: ``{url, status, headers, text}``.

    Redirects are followed by hand so every hop can be checked first."""
    for _ in range(5):
        parts = urlparse(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        if not resolves_publicly(parts.hostname):
            return None
        try:
            with requests.get(url, timeout=12, allow_redirects=False, stream=True) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers.get("Location", ""))
                    continue
                body = b""
                for chunk in r.iter_content(65536):
                    body += chunk
                    if len(body) >= limit:
                        break
                text = body.decode(r.encoding or "utf-8", "replace")
                if (r.encoding or "").lower() in ("", "iso-8859-1"):
                    text = body.decode("utf-8", "replace")  # requests' blind guess
                return {
                    "url": url,
                    "status": r.status_code,
                    "headers": dict(r.headers),
                    "text": text,
                }
        except (requests.RequestException, LookupError, ValueError):
            return None
    return None
