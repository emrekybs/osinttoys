"""Investigation export — HTML, PDF, STIX 2.1, GraphML, CSV, JSON.

``build_case(target, collected)`` turns every cached module output for a
target (plus the ``crossref`` correlation) into one case dict; the
``to_*`` functions render it.  Every format carries the SHA-256 of the
canonical JSON of the collected evidence, so a report can later be checked
against the raw data it was built from.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import html
import io
import itertools
import json
import re
import uuid
from datetime import UTC, datetime
from xml.sax.saxutils import escape as _xml_escape

from factories import exposure, netkit

FORMATS = {
    "json": ("application/json", "json"),
    "html": ("text/html; charset=utf-8", "html"),
    "pdf": ("application/pdf", "pdf"),
    "stix": ("application/stix+json;version=2.1", "stix.json"),
    "graphml": ("application/graphml+xml", "graphml"),
    "csv": ("text/csv; charset=utf-8", "csv"),
}
_NS = uuid.UUID("6f0d0c3e-9b2a-4a51-8a8e-1b9a0f1e7c11")


def xml_escape(text: str, entities: dict | None = None) -> str:
    """Escape for XML and drop the control characters XML forbids."""
    clean = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(text))
    return _xml_escape(clean, entities or {})


def _section(result, key):
    if isinstance(result, list):
        for item in result:
            if isinstance(item, dict) and key in item:
                return item[key]
    return None


def _status(result) -> str:
    raw = _section(result, "raw")
    if (
        isinstance(raw, list)
        and raw
        and isinstance(raw[0], dict)
        and raw[0].get("status") in ("Fail", "Warning")
    ):
        return raw[0]["status"]
    return "OK"


def _date(value) -> str:
    """One date style everywhere: ``2025-11-10 10:32``, a day, or a year."""
    v = str(value or "").strip()
    m = re.match(r"(\d{4})(?:[-/](\d{1,2})(?:[-/](\d{1,2}))?)?", v)
    if not m:
        return v[:16]
    day = "-".join(x if i == 0 else x.zfill(2) for i, x in enumerate(m.groups()) if x)
    clock = re.match(r"[T ](\d{2}:\d{2})", v[m.end() :])
    if not clock or clock[1] == "00:00":
        return day
    return f"{day} {clock[1]}"


def _events(case: dict) -> list[dict]:
    """Timeline for people, newest first. Breaches have their own section;
    the same event told by two modules is kept once."""
    out, seen = [], set()
    for ev in case.get("timeline") or []:
        if ev.get("module") in ("leaks", "leaklookup"):
            continue
        row = {
            "date": _date(ev.get("date")),
            "module": str(ev.get("module") or ""),
            "action": str(ev.get("action") or ""),
            "detail": str(ev.get("desc") or ""),
        }
        key = (row["date"], row["action"], row["detail"])
        if key not in seen:
            seen.add(key)
            out.append(row)
    out.sort(key=lambda e: e["date"], reverse=True)
    # fifty "key created" lines say less than one line with the count
    groups: dict[tuple, list[dict]] = {}
    for row in out:
        key = (row["module"], row["action"], row["detail"])
        groups.setdefault(key, []).append(row)
    for same in groups.values():
        if len(same) > 5:
            same[0]["detail"] = (
                f"{len(same)} times, {same[-1]['date'][:10]} to {same[0]['date'][:10]}"
            )
            for row in same[1:]:
                row["date"] = ""
    return [e for e in out if e["date"]]


def _split_accounts(report: dict) -> tuple[list[dict], list[dict], list[dict]]:
    """(supported profiles, single-source profiles, e-mail registrations)"""
    strong, weak, signups = [], [], []
    for a in report.get("accounts") or []:
        if a.get("kind") == "registration":
            signups.append(a)
        elif a.get("confidence") in ("confirmed", "likely") or a.get("underground"):
            strong.append(a)
        else:
            weak.append(a)
    signups.sort(key=lambda a: (a["confidence"] != "confirmed", a["platform"].lower()))
    return strong, weak, signups


def _signup_text(signups: list[dict]):
    """Label of a registration; names the address when there are several."""
    many = len({a["handle"] for a in signups}) > 1
    return lambda a: f"{a['platform']} · {a['handle']}" if many else a["platform"]


def _name(report: dict) -> dict | None:
    from modules.crossref.crossref_tasks import best_name

    return best_name(report)


def _plural(n: int, word: str, many: str = "") -> str:
    return f"{n:,} {word if n == 1 else many or word + 's'}"


def _findings(case: dict) -> list[str]:
    """The case in a few plain sentences (HTML and PDF summary)."""
    rep = case.get("report") or {}
    strong, weak, signups = _split_accounts(rep)
    facts = rep.get("exposure_summary") or {}
    out = []
    target = str(case.get("target", "")).lower()
    for item in _network(case):
        if item["name"] == target:
            fact = dict(item["facts"])
            if item["kind"] == "domain":
                who = fact.get("Registrant") or "an undisclosed owner"
                since = f" since {fact['Registered']}" if "Registered" in fact else ""
                out.append(f"{item['name']} is registered to {who}{since}.")
            else:
                where = fact.get("Location (approximate)")
                out.append(
                    f"{item['name']} belongs to {fact.get('Provider', 'an unknown network')}"
                    + (f", located around {where}." if where else ".")
                )
            out += [n["text"] + "." for n in item["notes"]]
    name = None if _is_network_case(case) else _name(rep)
    if name:
        out.append(
            f"Most reported name: {name['value']} ({', '.join(name['sources'])})."
        )
    if strong or (weak and not _is_network_case(case)):
        out.append(
            f"{_plural(len(strong), 'account')} backed by more than one source or by the "
            f"platform itself, {len(weak)} seen by a single source."
        )
    if signups:
        both = sum(1 for a in signups if a["confidence"] == "confirmed")
        mails = len({a["handle"] for a in signups})
        who = "The e-mail address is" if mails == 1 else f"{mails} e-mail addresses are"
        out.append(
            f"{who} registered on {_plural(len({a['platform'] for a in signups}), 'site')}"
            + (f", {both} of them verified by two scanners." if both else ".")
        )
    if facts.get("breaches"):
        span = facts["first_year"]
        if facts["last_year"] != span:
            span = f"{span}-{facts['last_year']}"
        out.append(
            f"Found in {_plural(facts['breaches'], 'data breach', 'data breaches')}"
            + (f" ({span})" if span else "")
            + f"; {facts['with_passwords']} of them exposed passwords."
        )
    if facts.get("infected_computers"):
        out.append(
            f"Credentials were stolen from {_plural(facts['infected_computers'], 'infected computer')}"
            f", most recently on {facts['last_infection'] or 'an unknown date'}."
        )
    act = case.get("activity") or {}
    if act.get("estimate"):
        out.append(f"Likely time zone: {act['estimate']} ({act.get('basis', '')}).")
    if not out:
        out.append("No source returned a finding for this selector.")
    return out


def _network(case: dict) -> list[dict]:
    return (case.get("report") or {}).get("infrastructure") or []


def _is_network_case(case: dict) -> bool:
    """The target is a domain or an address, not a person."""
    target = str(case.get("target", ""))
    return netkit.is_domain(target) or netkit.is_ip(target)


def _figures(case: dict) -> list[tuple[int, str, bool]]:
    """Headline numbers ``(n, label, is it bad)`` for this kind of target."""
    rep = case.get("report") or {}
    facts = rep.get("exposure_summary") or {}
    if _is_network_case(case):
        net = _network(case)
        ports = {(i["name"], p) for i in net for p in i["ports"]}
        return [
            (len({s for i in net for s in i["subdomains"]}), "subdomains", False),
            (
                len(
                    {a for i in net for a in i["addresses"]}
                    | {i["name"] for i in net if i["kind"] == "ip"}
                ),
                "IP addresses",
                False,
            ),
            (len(ports), "open ports", False),
            (len({v for i in net for v in i["vulns"]}), "known CVEs", True),
            (len(rep.get("employees") or []), "people", False),
            (sum(len(i["breaches"]) for i in net), "service breaches", True),
        ]
    strong, weak, signups = _split_accounts(rep)
    return [
        (len(strong) + len(weak), "accounts", False),
        (sum(a["confidence"] == "confirmed" for a in strong), "confirmed", False),
        (len(signups), "registrations", False),
        (facts.get("breaches", 0), "data breaches", True),
        (facts.get("infected_computers", 0), "infections", True),
        (len(case.get("places") or []), "places", False),
    ]


def _breach_years(rep: dict) -> list[tuple[str, int]]:
    """Breaches per year without gaps; [] when a chart would say nothing."""
    years = [b["date"][:4] for b in rep.get("breaches") or []]
    years = [int(y) for y in years if y.isdigit()]
    if len(years) < 5 or len(set(years)) < 3:
        return []
    return [(str(y), years.count(y)) for y in range(min(years), max(years) + 1)]


_CONFIDENCE = (
    "Confirmed: three or more independent sources, or the platform's own data. "
    "Likely: two sources, or the same profile picture. Candidate: one source only. "
    "For e-mail registrations, two scanners agreeing is confirmed and one is likely. "
    "A matching username is not proof of identity."
)


def build_case(
    target: str, collected: dict[tuple[str, str], list], report: dict | None = None
) -> dict:
    """Assemble the exportable case."""
    from modules.crossref.crossref_tasks import correlate

    report = report or correlate(target, collected)
    if "infrastructure" not in report:
        from factories import insights

        report = {**report, "infrastructure": insights.infrastructure(collected)}
    if "breaches" not in report:  # correlated by an older version
        found, infected = exposure.breaches(collected), exposure.stealers(collected)
        report = {
            **report,
            "breaches": found,
            "stealers": infected,
            "exposure_summary": exposure.summary(found, infected),
        }
    modules = {}
    timeline = []
    for (module, param), result in sorted(collected.items()):
        status = _status(result)
        reason = ""
        if status != "OK":
            reason = str((_section(result, "raw") or [{}])[0].get("reason", ""))[:200]
        modules.setdefault(module, {})[param] = {
            "status": status,
            "reason": reason,
            "result": result,
        }
        if status == "OK":
            for ev in _section(result, "timeline") or []:
                if isinstance(ev, dict) and ev.get("date"):
                    timeline.append({**ev, "module": module})
    timeline.sort(key=lambda e: str(e.get("date")))
    evidence = json.dumps(
        {f"{m}|{p}": r for (m, p), r in sorted(collected.items())},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    ).encode()
    try:
        from factories import insights

        places = insights.places(collected)
        activity = insights.activity(collected)
    except Exception:
        places, activity = [], {}
    return {
        "places": places,
        "activity": activity,
        "target": target,
        "generated": datetime.now(UTC).isoformat(timespec="seconds"),
        "tool": "OSINTToys",
        "evidence_sha256": hashlib.sha256(evidence).hexdigest(),
        "report": report,
        "modules": modules,
        "timeline": timeline,
    }


# ---------------------------------------------------------------------------
def to_json(case: dict) -> bytes:
    return json.dumps(case, indent=2, ensure_ascii=False, default=str).encode()


def _cell(value) -> str:
    """Spreadsheets run cells that start with = + - @: make those plain text."""
    text = str(value if value is not None else "")
    if text[:1] in ("=", "@", "\t", "\r") or (
        text[:1] in ("+", "-") and not re.fullmatch(r"[+-][\d\s().-]+", text)
    ):
        return "'" + text
    return text


def to_csv(case: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)

    def row(*values):
        w.writerow([_cell(v) for v in values])

    row(
        "type",
        "value",
        "platform",
        "confidence",
        "score",
        "sources",
        "url",
        "date",
        "details",
    )
    rep = case["report"]
    for acc in rep.get("accounts", []):
        row(
            acc.get("kind", "account"),
            acc["handle"],
            acc["platform"],
            acc["confidence"],
            acc["score"],
            ";".join(acc["sources"]),
            (acc["urls"] or [""])[0],
            "",
            "",
        )
    for key, rows in rep.get("identity", {}).items():
        for r in rows:
            row(key, r["value"], "", "", r["score"], ";".join(r["sources"]), "", "", "")
    for i in _network(case):
        module = "domaininfo" if i["kind"] == "domain" else "ipinfo"
        for note in i["notes"]:
            row(
                f"{i['kind']} note", i["name"], "", "", "", module, "", "", note["text"]
            )
        for label, value in i["facts"]:
            row(i["kind"], i["name"], label, "", "", module, "", "", value)
        for s in i["subdomains"]:
            row("subdomain", s, i["name"], "", "", module, "", "", "")
    for p in rep.get("employees") or []:
        row(
            "person",
            p["title"],
            "LinkedIn",
            "",
            "",
            "crosslinked",
            p["url"],
            "",
            p["subtitle"],
        )
    for r in rep.get("recovery") or []:
        row(
            f"recovery {r['kind']}",
            r["value"],
            r["site"],
            "",
            "",
            "emailreg",
            "",
            "",
            "",
        )
    for b in rep.get("breaches") or []:
        details = "; ".join(b["data"])
        if b["records"]:
            details = f"{b['records']} records: {details}".rstrip(": ")
        for sel in b["selectors"]:
            sources = ";".join(b["sources"])
            row("breach", sel, b["name"], "", "", sources, "", b["date"], details)
    for c in rep.get("stealers") or []:
        details = "; ".join(x for x in (c["computer"], c["system"], c["ip"]) if x)
        row(
            "infostealer",
            c["selector"],
            "Hudson Rock",
            "",
            "",
            "hudsonrock",
            "",
            c["date"],
            details,
        )
    for r in rep.get("exposure", []):
        for sel in r["selectors"]:
            row("exposure", sel, r["source"], "", "", r["source"], "", "", "")
    return buf.getvalue().encode("utf-8-sig")  # the mark makes Excel read UTF-8


# ---------------------------------------------------------------------------
def _graph(case: dict) -> tuple[list[dict], list[tuple[str, str, str]]]:
    rep = case["report"]
    nodes = {"target": {"id": "target", "label": case["target"], "type": "target"}}
    edges = []

    def node(nid, label, ntype, **attrs):
        nodes.setdefault(nid, {"id": nid, "label": label, "type": ntype, **attrs})
        return nid

    for acc in rep.get("accounts", []):
        nid = node(
            f"acc:{acc['platform']}:{acc['handle']}",
            f"{acc['platform']}/{acc['handle']}",
            "account",
            confidence=acc["confidence"],
            score=acc["score"],
            url=(acc["urls"] or [""])[0],
        )
        signup = acc.get("kind") == "registration"
        edges.append(("target", nid, "registered_at" if signup else "has_account"))
    for key in ("email", "phone", "name", "wallet", "location", "organization"):
        for row in rep.get("identity", {}).get(key, []):
            if row.get("doubtful"):
                continue
            nid = node(f"{key}:{row['value']}", row["value"], key, score=row["score"])
            edges.append(("target", nid, f"has_{key}"))
    for i in _network(case):
        own = i["name"] == str(case["target"]).lower()
        nid = (
            "target" if own else node(f"{i['kind']}:{i['name']}", i["name"], i["kind"])
        )
        if not own:
            edges.append(("target", nid, f"has_{i['kind']}"))
        for a in i["addresses"]:
            edges.append((nid, node(f"ip:{a}", a, "ip"), "resolves_to"))
        for s in i["subdomains"]:
            edges.append((nid, node(f"host:{s}", s, "subdomain"), "has_subdomain"))
    for match in rep.get("avatar_matches", []):
        ids = [f"acc:{p}:{h}" for p, h in match["accounts"]]
        for a, b in itertools.pairwise(ids):
            if a in nodes and b in nodes:
                edges.append((a, b, "same_avatar"))
    for row in rep.get("exposure", []):
        nid = node(f"exposure:{row['source']}", row["source"], "exposure")
        edges.append(("target", nid, "exposed_in"))
    return list(nodes.values()), edges


def to_graphml(case: dict) -> bytes:
    nodes, edges = _graph(case)
    keys = ["label", "type", "confidence", "score", "url"]
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
    ]
    for k in keys:
        out.append(f'  <key id="{k}" for="node" attr.name="{k}" attr.type="string"/>')
    out.append(
        '  <key id="relation" for="edge" attr.name="relation" attr.type="string"/>'
    )
    out.append(f'  <graph id="{xml_escape(case["target"])}" edgedefault="directed">')
    for n in nodes:
        out.append(f'    <node id="{xml_escape(n["id"], {chr(34): "&quot;"})}">')
        for k in keys:
            if n.get(k) not in (None, ""):
                out.append(f'      <data key="{k}">{xml_escape(str(n[k]))}</data>')
        out.append("    </node>")
    for i, (a, b, rel) in enumerate(edges):
        q = {chr(34): "&quot;"}
        out.append(
            f'    <edge id="e{i}" source="{xml_escape(a, q)}" target="{xml_escape(b, q)}"><data key="relation">{rel}</data></edge>'
        )
    out += ["  </graph>", "</graphml>"]
    return "\n".join(out).encode()


# ---------------------------------------------------------------------------
def _sid(kind: str, value: str) -> str:
    return f"{kind}--{uuid.uuid5(_NS, f'{kind}:{value}')}"


def to_stix(case: dict) -> bytes:
    """STIX 2.1 bundle: identity (individual) + observables + relationships."""
    now = case["generated"].replace("+00:00", "Z")
    rep = case["report"]
    common = {"spec_version": "2.1", "created": now, "modified": now}
    target_id = _sid("identity", case["target"])
    name = _name(rep)
    objects = [
        {
            "type": "identity",
            "id": target_id,
            **common,
            "name": name["value"] if name and name["score"] >= 2 else case["target"],
            "identity_class": "unknown" if _is_network_case(case) else "individual",
            "description": f"OSINT subject investigated with OSINTToys (selector: {case['target']}). "
            f"Evidence SHA-256: {case['evidence_sha256']}",
            "x_osinttoys_selector": case["target"],
        }
    ]
    observed = []

    def rel(src, dst, rtype="related-to", conf=None):
        r = {
            "type": "relationship",
            "id": _sid("relationship", f"{src}>{dst}>{rtype}"),
            **common,
            "relationship_type": rtype,
            "source_ref": src,
            "target_ref": dst,
        }
        if conf is not None:
            r["confidence"] = conf
        objects.append(r)

    conf_map = {"confirmed": 85, "likely": 60, "candidate": 30}
    for acc in rep.get("accounts", []):
        oid = _sid("user-account", f"{acc['platform']}|{acc['handle']}")
        objects.append(
            {
                "type": "user-account",
                "id": oid,
                "spec_version": "2.1",
                "account_login": acc["handle"],
                "account_type": str(acc["platform"]).lower(),
                **({"x_osinttoys_url": acc["urls"][0]} if acc["urls"] else {}),
                "x_osinttoys_sources": acc["sources"],
                "x_osinttoys_confidence": acc["confidence"],
            }
        )
        observed.append(oid)
        rel(target_id, oid, conf=conf_map.get(acc["confidence"]))
    for row in rep.get("identity", {}).get("email", []):
        oid = _sid("email-addr", row["value"])
        objects.append(
            {
                "type": "email-addr",
                "id": oid,
                "spec_version": "2.1",
                "value": row["value"],
            }
        )
        observed.append(oid)
        rel(target_id, oid, conf=min(90, 30 + 15 * row["score"]))
    for row in rep.get("identity", {}).get("wallet", []):
        oid = _sid("x-crypto-wallet", row["value"])
        objects.append(
            {
                "type": "x-crypto-wallet",
                "id": oid,
                "spec_version": "2.1",
                "value": row["value"],
            }
        )
        observed.append(oid)
        rel(target_id, oid)
    names = {}
    for i in _network(case):
        hosts = [i["name"], *i["subdomains"], *i["addresses"]]
        for value in hosts:
            if netkit.is_ip(value):
                names[value] = "ipv6-addr" if ":" in value else "ipv4-addr"
            else:
                names[value] = "domain-name"
    for value, kind in names.items():
        oid = _sid(kind, value)
        objects.append({"type": kind, "id": oid, "spec_version": "2.1", "value": value})
        observed.append(oid)
        rel(target_id, oid)
    if observed:
        objects.append(
            {
                "type": "observed-data",
                "id": _sid("observed-data", case["target"] + case["generated"]),
                **common,
                "first_observed": now,
                "last_observed": now,
                "number_observed": 1,
                "object_refs": observed,
            }
        )
    breached = ", ".join(b["name"] for b in rep.get("breaches") or [])
    for row in rep.get("exposure", []):
        nid = _sid("note", f"{case['target']}|{row['source']}")
        objects.append(
            {
                "type": "note",
                "id": nid,
                **common,
                "abstract": f"Exposure: {row['source']}",
                "content": f"Selectors found in {row['source']}: {', '.join(row['selectors'])}"
                + (f". Breaches: {breached}" if row["source"] == "leaks" else ""),
                "object_refs": [target_id],
            }
        )
    bundle = {
        "type": "bundle",
        "id": _sid("bundle", case["target"] + case["generated"]),
        "objects": objects,
    }
    return json.dumps(bundle, indent=2, ensure_ascii=False).encode()


# ---------------------------------------------------------------------------
_CSS = """
:root{--bg:#f7f4ee;--panel:#fff;--line:#e2dccf;--ink:#14213d;--dim:#5d6a82;--acc:#b04e07;
--ok:#1a7a50;--mid:#1f5fbf;--low:#5f6b83;--bad:#b9253a;--chip:#f3eee4}
@media (prefers-color-scheme:dark){:root{--bg:#0b1324;--panel:#14213d;--line:#2a3b5f;--ink:#f6efe4;--dim:#a7b1c6;
--acc:#f58f3c;--ok:#4fd39a;--mid:#86b6ff;--low:#a7b1c6;--bad:#ff7a86;--chip:#1c2c4e}}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:58px}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{background:#14213d;color:#f6efe4;border-bottom:3px solid #f27a1a}
.in{max-width:1120px;margin:0 auto;padding:0 18px}header .in{display:flex;gap:22px;align-items:center;padding-top:24px;padding-bottom:24px}
header img{width:88px;height:88px;flex:none}header p{margin:0;color:#c9cfdd;font-size:13px}header .kind{color:#f58f3c;font-weight:600}
h1{font-size:clamp(20px,4vw,30px);line-height:1.2;margin:2px 0 6px;overflow-wrap:anywhere}
nav{position:sticky;top:0;z-index:2;background:var(--panel);border-bottom:1px solid var(--line)}
nav .in{display:flex;gap:4px 18px;overflow-x:auto;padding-top:10px;padding-bottom:10px}
nav a{color:var(--ink);text-decoration:none;white-space:nowrap;font-size:13px}nav a:hover{color:var(--acc)}nav b{color:var(--dim);font-weight:400}
main.in{padding-top:24px;padding-bottom:40px}
h2{font-size:19px;margin:36px 0 4px}h2 b{color:var(--dim);font-weight:400}.note{color:var(--dim);font-size:13px;margin:0 0 12px;max-width:75ch}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:1px;background:var(--line);border:1px solid var(--line);border-radius:8px;overflow:hidden}
.card{background:var(--panel);padding:14px 16px;color:var(--dim);font-size:13px}.card b{display:block;font-size:26px;line-height:1.2;color:var(--ink)}.card b.bad{color:var(--bad)}
.sum{padding-left:20px;margin:18px 0 10px;max-width:80ch}.sum li{margin:4px 0}
.wrap{overflow-x:auto;background:var(--panel);border:1px solid var(--line);border-radius:8px}table{width:100%;border-collapse:collapse}@media (max-width:700px){.wrap table{min-width:640px}}
th,td{text-align:left;padding:8px 12px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:break-word}td:last-child,td.w{overflow-wrap:anywhere}tr:last-child td{border-bottom:0}
th{color:var(--dim);font-weight:600;font-size:12.5px;white-space:nowrap}td.n,td.d{white-space:nowrap;font-variant-numeric:tabular-nums}td.n,th.n{text-align:right}
td small{display:block;color:var(--dim)}a{color:var(--mid)}
.confirmed{color:var(--ok)}.likely{color:var(--mid)}.candidate{color:var(--low)}.bad{color:var(--bad)}.grade{font-weight:600}
.chips{display:flex;flex-wrap:wrap;gap:6px;list-style:none;margin:0;padding:0}.chips li{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:4px 10px;overflow-wrap:anywhere}
.chips a{color:inherit;text-decoration:none}.chips a:hover{text-decoration:underline}.chips li.confirmed,.chips li.likely{color:var(--ink)}
.chips li::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:7px;background:var(--low)}
.chips li.confirmed::before{background:var(--ok)}.chips li.likely::before{background:var(--mid)}
.chips.plain li::before{display:none}.facts th{width:210px;white-space:normal;vertical-align:top}
.notes{list-style:none;margin:0 0 12px;padding:0}.notes li{margin:5px 0}.notes b{display:inline-block;min-width:62px;font-size:12.5px}
.notes .high b{color:var(--bad)}.notes .medium b{color:var(--acc)}.notes .info b{color:var(--dim)}
figure{margin:0 0 16px;padding:14px 16px;background:var(--panel);border:1px solid var(--line);border-radius:8px}figcaption{color:var(--dim);font-size:13px}
.bars{display:flex;align-items:flex-end;gap:2px;height:140px;margin:6px 0 0;padding:0;list-style:none}.bars li{flex:1;max-width:48px;text-align:center}
.bars i{display:block;width:min(24px,78%);margin:0 auto;background:var(--mid);border-radius:4px 4px 0 0}.bars li:hover i{opacity:.75}
.bars span,.bars em{display:block;font:normal 11.5px/18px system-ui,sans-serif;color:var(--dim)}.bars em{border-top:1px solid var(--line)}
.tag{display:inline-block;background:var(--chip);border-radius:4px;padding:1px 7px;margin:1px 3px 1px 0;font-size:12.5px}.tag.bad{font-weight:600}
input[type=search]{width:100%;max-width:340px;margin:0 0 10px;padding:8px 12px;font:inherit;color:var(--ink);background:var(--panel);border:1px solid var(--line);border-radius:6px}
:focus-visible{outline:2px solid #f27a1a;outline-offset:2px}details summary{cursor:pointer;font-size:19px;font-weight:700;margin:36px 0 10px}
.thumbs img{width:56px;height:56px;object-fit:cover;border-radius:6px;margin-right:6px;border:1px solid var(--line)}
footer{border-top:1px solid var(--line);color:var(--dim);font-size:12.5px;padding:20px 0 40px;overflow-wrap:anywhere}footer strong{color:var(--ink)}
@media (max-width:600px){header img{width:56px;height:56px}header .in{gap:14px}}
@media print{:root{--bg:#fff;--panel:#fff;--line:#ccc;--ink:#14213d;--dim:#555;--ok:#1a7a50;--mid:#1f5fbf;--low:#555;--bad:#b9253a;--chip:#f1f1f1}
nav,input[type=search]{display:none}header{-webkit-print-color-adjust:exact;print-color-adjust:exact}tr{break-inside:avoid}h2{break-after:avoid}}
"""
# live filter for the long lists; the report works without it
_JS = """
document.querySelectorAll('input[data-for]').forEach(function(i){i.hidden=false;i.addEventListener('input',function(){
var q=i.value.trim().toLowerCase();document.querySelectorAll('#'+i.dataset.for+' [data-row]').forEach(function(r){
r.hidden=q!==''&&r.textContent.toLowerCase().indexOf(q)<0})})});
"""


def _e(v) -> str:
    return html.escape(str(v if v is not None else ""))


def _a(url: str, text: str = "") -> str:
    if not str(url).startswith(("http://", "https://")):
        return _e(text or url)
    return (
        f'<a href="{_e(url)}" rel="noreferrer noopener" target="_blank">'
        f"{_e(text or url)}</a>"
    )


_KIND = {True: "Domain and network", False: "Identity investigation"}
_PEOPLE_NOTE = (
    "Public LinkedIn profiles found by company name. Namesakes and former staff "
    "can be among them: check each one."
)
_LEVEL = {"high": "High", "medium": "Medium", "info": "Note"}


def _bars(years: list[tuple[str, int]]) -> str:
    """Breaches per year: one series, so one colour and no legend."""
    if not years:
        return ""
    top = max(n for _, n in years)
    bars = "".join(
        f"<li title='{y}: {n}'><span>{n if n == top else ''}</span>"
        f"<i style='height:{round(96 * n / top)}px'></i><em>{y[2:] if len(years) > 12 else y}</em></li>"
        for y, n in years
    )
    return (
        f"<figure><figcaption>Breaches per year, {years[0][0]} to {years[-1][0]}</figcaption>"
        f"<ol class='bars'>{bars}</ol></figure>"
    )


def to_html(case: dict) -> bytes:
    """One self-contained page: no external files, readable offline, printable."""
    rep = case["report"]
    strong, weak, signups = _split_accounts(rep)
    name = _name(rep)
    sections: list[tuple[str, str, int, str]] = []  # id, title, count, body

    def table(head, rows):
        cells = "".join(
            f"<th{' class=n' if h in ('Records', 'Stolen logins') else ''}>{h}</th>"
            for h in head
        )
        return (
            f"<div class='wrap'><table><thead><tr>{cells}</tr></thead>"
            f"<tbody>{''.join(f'<tr data-row>{r}</tr>' for r in rows)}</tbody></table></div>"
        )

    def add(sid, title, rows, body, note=""):
        if not rows:
            return
        search = (
            f"<input type='search' hidden data-for='{sid}' placeholder='Filter this list' "
            f"aria-label='Filter {_e(title.lower())}'>"
            if len(rows) > 15
            else ""
        )
        note = f"<p class='note'>{_e(note)}</p>" if note else ""
        sections.append((sid, title, len(rows), note + search + body))

    signup_text = _signup_text(signups)

    def chips(rows, text):
        return (
            "<ul class='chips'>"
            + "".join(
                f"<li data-row class='{a['confidence']}' title='{_e(', '.join(a['sources']))}'>"
                f"{_a((a['urls'] or [''])[0], text(a))}</li>"
                for a in rows
            )
            + "</ul>"
        )

    years = _breach_years(rep)
    for i in _network(case):
        notes = "".join(
            f"<li class='{n['level']}'><b>{_LEVEL[n['level']]}</b> {_e(n['text'])}</li>"
            for n in i["notes"]
        )
        rows = [f"<th scope='row'>{_e(k)}</th><td>{_e(v)}</td>" for k, v in i["facts"]]
        rows += [
            f"<th scope='row'>Breached: {_e(b['name'])}</th><td>{_e(_date(b['date']))} · "
            f"{b['records']:,} records · {_e(', '.join(b['data']))}</td>"
            for b in i["breaches"]
        ]
        add(
            "net-" + re.sub(r"[^a-z0-9]+", "-", i["name"]),
            _e(i["name"]),
            rows,
            (f"<ul class='notes'>{notes}</ul>" if notes else "")
            + f"<div class='wrap'><table class='facts'><tbody>{''.join(f'<tr>{r}</tr>' for r in rows)}</tbody></table></div>",
        )
        for label, hosts, word in (
            ("subdomains", i["subdomains"], "Subdomains of"),
            ("hosted", i["hosted"], "Sites on"),
        ):
            add(
                label + "-" + re.sub(r"[^a-z0-9]+", "-", i["name"]),
                f"{word} {_e(i['name'])}",
                hosts,
                "<ul class='chips plain'>"
                + "".join(f"<li data-row>{_e(h)}</li>" for h in hosts)
                + "</ul>",
            )
    rows = [
        f"<td>{_e(p['title'])}</td><td>{_e(p['subtitle'])}</td><td>{_a(p['url'])}</td>"
        for p in rep.get("employees") or []
    ]
    add(
        "people",
        "People",
        rows,
        table(["Name", "Position", "Link"], rows),
        _PEOPLE_NOTE,
    )

    rows = []
    for a in strong:
        flags = "<small class='bad'>underground forum</small>" * bool(
            a.get("underground")
        ) + "<small>same profile picture</small>" * bool(a.get("avatar_match"))
        rows.append(
            f"<td><span class='grade {a['confidence']}'>{a['confidence']}</span>"
            f"<small>{_plural(a['score'], 'source')}</small></td>"
            f"<td>{_e(a['platform'])}{flags}</td><td class='w'>{_e(a['handle'])}</td>"
            f"<td>{_e(', '.join(a['sources']))}</td><td>{_a((a['urls'] or [''])[0])}</td>"
        )
    add(
        "accounts",
        "Accounts",
        rows,
        table(["Confidence", "Platform", "Handle", "Found by", "Link"], rows),
        _CONFIDENCE,
    )
    add(
        "leads",
        "Single-source hits",
        weak,
        chips(weak, lambda a: f"{a['platform']} · {a['handle']}"),
        "Each reported by one source only: leads to verify, not findings.",
    )
    add(
        "registrations",
        "E-mail registrations",
        signups,
        chips(signups, signup_text),
        "Sites that answered that the address has an account there. "
        "Green: two scanners agree. Blue: one scanner.",
    )

    recovery = [
        f"<td>{_e(r['site'])}</td><td>{_e(r['kind'])}</td><td>{_e(r['value'])}</td><td>{_e(r['selector'])}</td>"
        for r in rep.get("recovery") or []
    ]
    add(
        "recovery",
        "Recovery hints",
        recovery,
        table(["Site", "Kind", "Masked value", "Selector"], recovery),
    )

    rows = []
    for key, title in (
        ("name", "Name"),
        ("email", "E-mail"),
        ("phone", "Phone"),
        ("username", "Username"),
        ("location", "Location"),
        ("organization", "Organisation"),
        ("wallet", "Wallet"),
        ("url", "Website"),
        ("bio", "Bio"),
    ):
        for r in (rep.get("identity", {}).get(key) or [])[:20]:
            doubt = (
                "<small>does not look like a name</small>" if r.get("doubtful") else ""
            )
            rows.append(
                f"<td>{title}</td><td class='w'>{_e(r['value'])}{doubt}</td><td>{_e(', '.join(r['sources']))}</td>"
            )
    add("identity", "Identity", rows, table(["Type", "Value", "Reported by"], rows))

    rows = [
        "<td class='thumbs'>"
        + "".join(
            f'<img src="{_e(p)}" alt="" loading="lazy" referrerpolicy="no-referrer">'
            for p in m["pictures"][:6]
            if str(p).startswith(("http://", "https://"))
        )
        + f"</td><td>{_e(' = '.join(f'{p}/{h}' for p, h in m['accounts']))}</td><td>{m['distance']}/64</td>"
        for m in rep.get("avatar_matches", [])
    ]
    add(
        "avatars",
        "Same profile picture",
        rows,
        table(["Pictures", "Accounts", "Hash distance"], rows),
    )

    # the selector column only says something when there are several
    many = len({x for b in rep.get("breaches") or [] for x in b["selectors"]}) > 1
    rows = [
        f"<td>{_e(b['name'])}<small>{_e(b['industry'])}</small></td><td class='d'>{_e(_date(b['date']))}</td>"
        f"<td class='n'>{format(b['records'], ',') if b['records'] else '—'}</td><td>"
        + (
            "".join(
                f"<span class='tag{' bad' if exposure.is_sensitive(d) else ''}'>{_e(d)}</span>"
                for d in b["data"]
            )
            or "not stated"
        )
        + "</td>"
        + (f"<td>{_e(', '.join(b['selectors']))}</td>" if many else "")
        for b in rep.get("breaches") or []
    ]
    add(
        "breaches",
        "Data breaches",
        rows,
        _bars(years)
        + table(
            ["Breach", "Date", "Records", "Exposed data"] + ["Selector"] * many, rows
        ),
        "Newest first. Red marks data that opens accounts or allows impersonation.",
    )
    infected = [
        f"<td class='d'>{_e(c['date'] or '—')}</td><td>{_e(c['computer'] or '—')}</td><td>{_e(c['system'] or '—')}</td>"
        f"<td>{_e(c['ip'] or '—')}</td><td class='n'>{c['services']}</td><td>{_e(c['selector'])}</td>"
        for c in rep.get("stealers") or []
    ]
    add(
        "infostealers",
        "Infostealer infections",
        infected,
        table(
            ["Date", "Computer", "System", "IP address", "Stolen logins", "Selector"],
            infected,
        ),
        "Computers infected by malware that stole saved logins including this selector.",
    )
    other = [
        f"<td class='bad'>{_e(r['source'])}</td><td>{_e(', '.join(r['selectors']))}</td>"
        for r in rep.get("exposure", [])
        if not (r["source"] == "leaks" and rep.get("breaches"))
        and not (r["source"] == "hudsonrock" and infected)
    ]
    add("exposure", "Other exposure", other, table(["Source", "Selectors"], other))

    rows = [
        f"<td>{_e(p.get('name') or '—')}</td><td>{_e(p.get('kind'))}</td><td>"
        + _a(
            f"https://www.openstreetmap.org/?mlat={p['lat']}&mlon={p['lng']}#map=12/{p['lat']}/{p['lng']}",
            f"{float(p['lat']):.4f}, {float(p['lng']):.4f}",
        )
        + f"</td><td>{_e(p.get('source'))}</td>"
        for p in case.get("places") or []
        if p.get("lat") is not None
    ]
    add(
        "places",
        "Places",
        rows,
        table(["Place", "Kind", "Map", "Source"], rows),
    )

    rows = [
        f"<td class='d'>{_e(e['date'])}</td><td>{_e(e['module'])}</td><td>{_e(e['action'])}"
        + (f"<small>{_e(e['detail'][:300])}</small>" if e["detail"] else "")
        + "</td>"
        for e in _events(case)[:500]
    ]
    add(
        "timeline",
        "Timeline",
        rows,
        table(["Date (UTC)", "Module", "Event"], rows),
        "Newest first. Breaches are listed in their own section.",
    )

    checked = [
        f"<td>{_e(m)}</td><td>{_e(p)}</td><td class='{ {'OK': 'confirmed', 'Fail': 'bad'}.get(v['status'], 'candidate') }'>"
        f"{_e(v['status'])}</td><td>{_e(v['reason'])}</td>"
        for m, params in sorted(case["modules"].items())
        for p, v in params.items()
    ]
    answered = sum(
        1 for m in case["modules"].values() for v in m.values() if v["status"] == "OK"
    )

    def card(n, label, cls=""):
        return f'<div class="card"><b{cls}>{n:,}</b>{label}</div>'

    def alarm(n):
        return ' class="bad"' if n else ""

    cards = "".join(
        card(n, label, alarm(bad and n)) for n, label, bad in _figures(case)
    )
    logo = _logo_path()
    mark = ""
    if logo:
        with open(logo, "rb") as fh:
            data = base64.b64encode(fh.read()).decode()
        mark = f'<img src="data:image/png;base64,{data}" alt="OSINTToys">'
    nav = "".join(f'<a href="#{i}">{t} <b>{n}</b></a>' for i, t, n, _ in sections)
    body = "".join(
        f'<section id="{i}"><h2>{t} <b>{n}</b></h2>{b}</section>'
        for i, t, n, b in sections
    )
    who = ""
    if name and not _is_network_case(case):
        who = f"Reported name: {_e(name['value'])} · "
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer">
<title>OSINTToys case: {_e(case["target"])}</title><style>{_CSS}</style></head><body>
<header><div class="in">{mark}<div><p class="kind">{_KIND[_is_network_case(case)]} report</p><h1>{_e(case["target"])}</h1>
<p>{who}Case {_e(case["evidence_sha256"][:12].upper())} · {_e(_date(case["generated"]))} UTC · {answered} of {len(checked)} checks answered</p></div></div></header>
<nav aria-label="Sections"><div class="in">{nav}<a href="#checked">Sources checked <b>{len(checked)}</b></a></div></nav>
<main class="in"><div class="cards">{cards}</div>
<ul class="sum">{"".join(f"<li>{_e(x)}</li>" for x in _findings(case))}</ul>
{body}
<details id="checked"><summary>Sources checked</summary>{table(["Module", "Selector", "Status", "Detail"], checked)}</details>
</main><footer><div class="in"><strong>Powered by OSINT Community</strong> · #OSINTforGood · Made with {_e(case["tool"])}<br>
Evidence SHA-256: {case["evidence_sha256"]}. The hash covers every raw module result; keep the JSON export to verify it. Public sources only.
</div></footer><script>{_JS}</script></body></html>"""
    return doc.encode()


# ---------------------------------------------------------------------------
# PDF report
# ---------------------------------------------------------------------------
_PDF_FONTS = {"regular": "Helvetica", "bold": "Helvetica-Bold"}


def _pdf_fonts() -> dict:
    """DejaVu Sans (bundled) covers Turkish and most Latin/Cyrillic text."""
    from pathlib import Path

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if _PDF_FONTS["regular"] == "OT-Sans":
        return _PDF_FONTS
    here = Path(__file__).resolve().parent / "fonts"
    try:
        pdfmetrics.registerFont(TTFont("OT-Sans", str(here / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(
            TTFont("OT-Sans-Bold", str(here / "DejaVuSans-Bold.ttf"))
        )
        pdfmetrics.registerFontFamily("OT-Sans", normal="OT-Sans", bold="OT-Sans-Bold")
        _PDF_FONTS.update(regular="OT-Sans", bold="OT-Sans-Bold")
    except Exception:  # fonts missing: core fonts still render ASCII
        pass
    return _PDF_FONTS


def _logo_path() -> str | None:
    from pathlib import Path

    base = Path(__file__).resolve().parents[1]
    # the square mark (magnifier + robot), drawn on the navy band
    for cand in (
        base / "frontend_dist" / "assets" / "images" / "osinttoys-mark-light.png",
        base.parent / "tools" / "ui_build" / "assets" / "osinttoys-mark-light.png",
    ):
        if cand.is_file():
            return str(cand)
    return None


def _year_chart(years: list[tuple[str, int]], width: float, font: str):
    """Breaches per year as a bar chart (one series: one colour, no legend)."""
    from reportlab.graphics.shapes import Drawing, Line, Path, String
    from reportlab.lib.colors import HexColor

    height, base, plot = 96, 14, 58
    d = Drawing(width, height)
    muted = HexColor("#5f6f7b")
    d.add(
        String(
            0,
            height - 9,
            "Breaches per year",
            fontName=font,
            fontSize=8,
            fillColor=muted,
        )
    )
    top = max(n for _, n in years)
    slot = min(width / len(years), 46)
    bar = min(slot - 2, 20)
    d.add(Line(0, base, slot * len(years), base, strokeColor=HexColor("#d5dee5")))
    for i, (year, n) in enumerate(years):
        x, mid = slot * i + (slot - bar) / 2, slot * (i + 0.5)
        h = plot * n / top
        if n:
            r = min(3, h / 2, bar / 2)
            p = Path(fillColor=HexColor("#1f6fb8"), strokeColor=None)
            p.moveTo(x, base)
            p.lineTo(x, base + h - r)
            p.curveTo(x, base + h, x, base + h, x + r, base + h)
            p.lineTo(x + bar - r, base + h)
            p.curveTo(x + bar, base + h, x + bar, base + h, x + bar, base + h - r)
            p.lineTo(x + bar, base)
            p.closePath()
            d.add(p)
        if n == top or i == len(years) - 1:  # the peak and the latest year
            d.add(
                String(mid, base + h + 3, str(n), fontName=font, fontSize=7.5,
                       textAnchor="middle", fillColor=HexColor("#0f1b24"))
            )  # fmt: skip
        d.add(
            String(
                mid,
                4,
                year,
                fontName=font,
                fontSize=6.8,
                textAnchor="middle",
                fillColor=muted,
            )
        )
    return d


def to_pdf(case: dict) -> bytes:
    """A4 investigation report. The first page stands alone: key figures,
    findings and linked contents; every section follows from page 2.

    Column widths are fixed (no auto-sizing) and long values wrap inside
    their cell, so the layout never shifts with the data."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        CondPageBreak,
        KeepTogether,
        PageBreak,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )
    from reportlab.platypus.tableofcontents import TableOfContents

    fonts = _pdf_fonts()
    REG, BOLD = fonts["regular"], fonts["bold"]
    INK = colors.HexColor("#0f1b24")
    MUTED = colors.HexColor("#5f6f7b")
    LINE = colors.HexColor("#d5dee5")
    ACCENT = colors.HexColor("#f27a1a")
    BAND = colors.HexColor("#14213d")
    PALE = colors.HexColor("#f4f1ea")
    BAD = "#b3263e"
    GRADE = {
        "confirmed": colors.HexColor("#0f8a5f"),
        "likely": colors.HexColor("#1f6fb8"),
        "candidate": colors.HexColor("#6b7782"),
    }

    W, H = A4
    M = 16 * mm
    CW = W - 2 * M  # content width

    body = ParagraphStyle(
        "b", fontName=REG, fontSize=8.6, leading=11.2, textColor=INK, alignment=TA_LEFT
    )
    small = ParagraphStyle("s", parent=body, fontSize=7.6, leading=9.6, textColor=MUTED)
    cell = ParagraphStyle("c", parent=body, fontSize=8, leading=10.2)
    head = ParagraphStyle(
        "h",
        parent=body,
        fontName=BOLD,
        fontSize=7.8,
        leading=10,
        textColor=BAND,
    )
    h2 = ParagraphStyle(
        "h2",
        parent=body,
        fontName=BOLD,
        fontSize=14,
        leading=18,
        textColor=BAND,
        spaceBefore=14,
        spaceAfter=3,
        keepWithNext=1,
    )
    kpi_n = ParagraphStyle(
        "kn", parent=body, fontName=BOLD, fontSize=19, leading=23, textColor=BAND
    )
    kpi_l = ParagraphStyle("kl", parent=small, fontSize=7.6, leading=9.6)
    finding = ParagraphStyle(
        "f", parent=body, fontSize=9.6, leading=13.6, leftIndent=11, bulletIndent=0,
        spaceAfter=3.5,
    )  # fmt: skip
    lead = ParagraphStyle(
        "lead", parent=h2, fontSize=11.5, leading=15, spaceBefore=8, spaceAfter=5
    )

    rep = case.get("report") or {}
    target = str(case.get("target", ""))
    strong, weak, signups = _split_accounts(rep)
    identity = rep.get("identity", {}) or {}
    modules = case.get("modules", {}) or {}
    status_rows = [
        (m, p, info.get("status", ""), info.get("reason", ""))
        for m, per in sorted(modules.items())
        for p, info in sorted(per.items())
    ]
    ok_n = sum(1 for r in status_rows if r[2] == "OK")
    case_id = str(case.get("evidence_sha256", ""))[:12].upper()
    network = _is_network_case(case)
    name = None if network else _name(rep)
    logo = _logo_path()

    def P(text, style=cell):
        return Paragraph(_e(text), style)

    def link(url, text=None):
        u = str(url or "")
        if not u.startswith(("http://", "https://")):
            return P(text or u)
        return Paragraph(
            f'<link href="{html.escape(u, quote=True)}" color="#1f6fb8">{_e(text or u)}</link>',
            cell,
        )

    def section(title, flow, count=None):
        text = _e(title)
        if count is not None:
            text += f' <font name="{REG}" color="#5f6f7b">{count:,}</font>'
        heading = Paragraph(text, h2)
        heading.toc = title if count is None else f"{title} ({count:,})"
        rule = Table([[""]], colWidths=[CW], rowHeights=[1])
        rule.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, -1), 1, ACCENT)]))
        # heading + rule stay together; long tables split across pages
        # never leave a heading alone at the bottom of a page
        return [
            CondPageBreak(42 * mm),
            KeepTogether([heading, rule, Spacer(1, 4)]),
            *flow,
        ]

    def table(headers, rows, widths_mm, empty="Nothing found."):
        if not rows:
            return [Paragraph(_e(empty), small), Spacer(1, 4)]
        widths = [w * mm for w in widths_mm]
        scale = CW / sum(widths)
        widths = [w * scale for w in widths]
        data = [[Paragraph(_e(h), head) for h in headers], *rows]
        t = Table(data, colWidths=widths, repeatRows=1)
        style = [
            ("BACKGROUND", (0, 0), (-1, 0), PALE),
            ("LINEBELOW", (0, 0), (-1, 0), 0.7, BAND),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE),
        ]
        t.setStyle(TableStyle(style))
        return [t, Spacer(1, 6)]

    # --- page decoration ------------------------------------------------
    def footer(c, doc):
        c.setStrokeColor(LINE)
        c.setLineWidth(0.5)
        c.line(M, 12 * mm, W - M, 12 * mm)
        c.setFont(REG, 7)
        c.setFillColor(MUTED)
        c.drawString(
            M,
            8.5 * mm,
            f"Powered by OSINT Community · #OSINTforGood · Case {case_id} · Confidential",
        )
        c.drawRightString(W - M, 8.5 * mm, f"Page {doc.page} of {doc.total}")

    def inner(c, doc):
        c.saveState()
        c.setFillColor(BAND)
        c.rect(0, H - 11 * mm, W, 11 * mm, stroke=0, fill=1)
        if logo:
            c.drawImage(logo, M, H - 9.4 * mm, 7.8 * mm, 7.8 * mm, mask="auto")
        c.setFillColor(colors.white)
        c.setFont(BOLD, 8.5)
        c.drawString(M + 11 * mm, H - 6.8 * mm, "OSINTToys")
        c.setFont(REG, 8)
        c.setFillColor(colors.HexColor("#f9c79c"))
        c.drawRightString(W - M, H - 6.8 * mm, target[:80])
        footer(c, doc)
        c.restoreState()

    class Report(SimpleDocTemplate):
        """Fills the contents, the bookmarks and "page n of N" (known after
        the first of the two passes ``multiBuild`` always makes)."""

        total = 0

        def afterFlowable(self, flowable):
            text = getattr(flowable, "toc", None)
            if text:
                key = f"sec-{self.seen}"
                self.seen += 1
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(text, key, 0)
                self.notify("TOCEntry", (0, _e(text), self.page, key))

        def beforeDocument(self):
            self.seen = 0

        def _endBuild(self):
            self.total = self.page
            super()._endBuild()

    def cover(c, _doc):
        band = 62 * mm
        c.saveState()
        c.setFillColor(BAND)
        c.rect(0, H - band, W, band, stroke=0, fill=1)
        c.setFillColor(ACCENT)
        c.rect(0, H - band, W, 1.6, stroke=0, fill=1)
        if logo:
            c.drawImage(logo, M, H - band + 14 * mm, 34 * mm, 34 * mm, mask="auto")
        x = M + 42 * mm
        c.setFillColor(colors.HexColor("#f27a1a"))
        c.setFont(BOLD, 10.5)
        c.drawString(x, H - 18 * mm, f"{_KIND[network]} report")
        c.setFillColor(colors.white)
        size, room = 22, W - M - x
        while size > 11 and c.stringWidth(target, BOLD, size) > room:
            size -= 1
        title = target
        while c.stringWidth(title, BOLD, size) > room:
            title = title[:-2] + "…"
        c.setFont(BOLD, size)
        c.drawString(x, H - 29 * mm, title)
        c.setFont(REG, 9.5)
        c.setFillColor(colors.HexColor("#d9d2c6"))
        c.drawString(
            x,
            H - 37 * mm,
            "Public records, infrastructure and exposure"
            if network
            else f"Reported name: {name['value'][:50]}"
            if name
            else "Reported name: none found",
        )
        c.drawString(
            x,
            H - 43 * mm,
            f"Generated: {str(case.get('generated', ''))[:19].replace('T', ' ')} UTC",
        )
        c.drawString(
            x,
            H - 49 * mm,
            f"Case {case_id}  ·  {ok_n} of {len(status_rows)} checks answered",
        )
        footer(c, _doc)
        c.restoreState()

    story: list = [Spacer(1, 52 * mm)]

    # --- summary figures ----------------------------------------------------
    def kpi(n, label, bad):
        number = f'<font color="{BAD}">{n:,}</font>' if bad and n else f"{n:,}"
        return [
            Paragraph(number, kpi_n),
            Paragraph(_e(label[0].upper() + label[1:]), kpi_l),
        ]

    figures = [kpi(*f) for f in _figures(case)]
    kt = Table([figures], colWidths=[CW / 6] * 6)
    kt.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                ("LINEAFTER", (0, 0), (-2, -1), 0.5, LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
            ]
        )
    )
    contents = TableOfContents()
    contents.levelStyles = [
        ParagraphStyle(
            "toc", parent=body, fontSize=9.2, leading=15, textColor=BAND, rightIndent=0
        )
    ]
    contents.dotsMinLevel = 0
    story += [
        kt,
        Spacer(1, 4),
        Paragraph("Key findings", lead),
        *(Paragraph(_e(f), finding, bulletText="•") for f in _findings(case)),
        Spacer(1, 6),
        Paragraph("Contents", lead),
        contents,
    ]
    if strong or weak or signups:
        story += [
            Paragraph("How to read the confidence", lead),
            Paragraph(_e(_CONFIDENCE), small),
        ]
    story.append(PageBreak())

    def grid(items, columns=3):
        """Compact cells, several per row (``items``: text, url, grade)."""
        cells = []
        for text, url, g in items:
            dot = (
                f'<font color="{GRADE[g].hexval().replace("0x", "#")}">●</font> '
                if g in GRADE
                else ""
            )
            label = _e(text)
            if str(url).startswith(("http://", "https://")):
                label = f'<link href="{html.escape(url, quote=True)}" color="#1f6fb8">{label}</link>'
            cells.append(Paragraph(dot + label, cell))
        rows = [cells[i : i + columns] for i in range(0, len(cells), columns)]
        rows[-1] += [P("")] * (columns - len(rows[-1]))
        t = Table(rows, colWidths=[CW / columns] * columns)
        t.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE),
                ]
            )
        )
        return t

    # --- domains and addresses ------------------------------------------------
    tone = {"high": BAD, "medium": "#a14a00", "info": "#5f6f7b"}
    for item in _network(case):
        flow = [
            Paragraph(
                f'<font name="{BOLD}" color="{tone[n["level"]]}">{_LEVEL[n["level"]]}</font>  {_e(n["text"])}',
                ParagraphStyle("note", parent=body, spaceAfter=2.5),
            )
            for n in item["notes"]
        ]
        if flow:
            flow.append(Spacer(1, 4))
        rows = [
            [Paragraph(_e(k), head), P(v[:600])]
            for k, v in item["facts"]
        ]  # fmt: skip
        rows += [
            [
                Paragraph(_e(f"Breached: {b['name']}"), head),
                P(
                    f"{_date(b['date'])} · {b['records']:,} records · {', '.join(b['data'])}"
                ),
            ]
            for b in item["breaches"]
        ]
        if rows:
            t = Table(rows, colWidths=[44 * mm, CW - 44 * mm])
            t.setStyle(
                TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                        ("LEFTPADDING", (0, 0), (-1, -1), 5),
                        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
                        ("BACKGROUND", (0, 0), (0, -1), PALE),
                    ]
                )
            )
            flow += [t, Spacer(1, 6)]
        story += section(item["name"], flow)
        for title, hosts in (
            (f"Subdomains of {item['name']}", item["subdomains"]),
            (f"Sites on {item['name']}", item["hosted"]),
        ):
            if hosts:
                flow = [grid([(h, "", "") for h in hosts[:150]]), Spacer(1, 6)]
                if len(hosts) > 150:
                    flow.append(
                        Paragraph(
                            f"{len(hosts) - 150:,} more in the HTML and CSV exports.",
                            small,
                        )
                    )
                story += section(title, flow, len(hosts))
    people = rep.get("employees") or []
    if people:
        story += section(
            "People",
            [
                Paragraph(_PEOPLE_NOTE, small),
                Spacer(1, 4),
                *table(
                    ["Name", "Position", "Link"],
                    [
                        [P(e["title"]), P(e["subtitle"]), link(e["url"])]
                        for e in people[:80]
                    ],
                    [44, 64, 70],
                ),
            ],
            len(people),
        )

    # --- accounts -------------------------------------------------------------
    acc_rows = []
    for a in strong:
        g = a.get("confidence", "candidate")
        badge = Paragraph(
            f'<font color="{GRADE.get(g, MUTED).hexval().replace("0x", "#")}"><b>{_e(g)}</b></font>'
            f'<br/><font size="6.8" color="#5f6f7b">{_plural(a.get("score", 0), "source")}</font>',
            cell,
        )
        plat = a.get("platform", "")
        if a.get("underground"):
            plat += " ⚠"
        acc_rows.append(
            [
                badge,
                P(plat),
                P(a.get("handle", "")),
                P(", ".join(a.get("sources", []))),
                link((a.get("urls") or [""])[0]),
            ]
        )
    if strong or not network:
        story += section(
            "Accounts",
            table(
                ["Confidence", "Platform", "Handle", "Found by", "Link"],
                acc_rows,
                [24, 30, 36, 36, 52],
                empty="No account is supported by more than one source.",
            ),
            len(strong),
        )
    if weak:
        story += section(
            "Single-source hits",
            [
                Paragraph(
                    "Each reported by one source only: leads to verify, not findings.",
                    small,
                ),
                Spacer(1, 4),
                grid(
                    [
                        (
                            f"{a.get('platform', '')} · {a.get('handle', '')}",
                            (a.get("urls") or [""])[0],
                            "",
                        )
                        for a in weak
                    ]
                ),
                Spacer(1, 6),
            ],
            len(weak),
        )
    signup_text = _signup_text(signups)
    if signups:
        story += section(
            "E-mail registrations",
            [
                Paragraph(
                    "Sites that answered that the address has an account there. "
                    f'<font color="{GRADE["confirmed"].hexval().replace("0x", "#")}">●</font> two scanners agree  '
                    f'<font color="{GRADE["likely"].hexval().replace("0x", "#")}">●</font> one scanner',
                    small,
                ),
                Spacer(1, 4),
                grid(
                    [
                        (signup_text(a), (a["urls"] or [""])[0], a["confidence"])
                        for a in signups
                    ],
                    4 if len({a["handle"] for a in signups}) == 1 else 2,
                ),
                Spacer(1, 6),
            ],
            len(signups),
        )
    recovery = rep.get("recovery") or []
    if recovery:
        story += section(
            "Recovery hints",
            table(
                ["Site", "Kind", "Masked value", "Selector"],
                [
                    [P(h["site"]), P(h["kind"]), P(h["value"]), P(h["selector"])]
                    for h in recovery
                ],
                [40, 24, 60, 54],
            ),
        )

    # --- identity -----------------------------------------------------------------
    label = {
        "name": "Name",
        "email": "E-mail",
        "phone": "Phone",
        "username": "Username",
        "location": "Location",
        "organization": "Organisation",
        "wallet": "Wallet",
        "url": "Website",
    }
    id_rows = [
        [
            P(label[k]),
            P(r["value"]),
            P(str(r.get("score", ""))),
            P(", ".join(r.get("sources", []))),
        ]
        for k in label
        for r in [x for x in identity.get(k) or [] if not x.get("doubtful")][:12]
    ]
    if id_rows:
        story += section(
            "Identity attributes",
            table(
                ["Type", "Value", "Sources", "Reported by"], id_rows, [24, 68, 18, 68]
            ),
        )

    # --- places ---------------------------------------------------------------------
    pl_rows = [
        [
            P(p.get("name") or "—"),
            P(p.get("kind", "")),
            link(
                f"https://www.openstreetmap.org/?mlat={p['lat']}&mlon={p['lng']}#map=12/{p['lat']}/{p['lng']}",
                f"{float(p['lat']):.4f}, {float(p['lng']):.4f}",
            ),
            P(p.get("source", "")),
        ]
        for p in (case.get("places") or [])[:40]
        if p.get("lat") is not None
    ]
    if pl_rows:
        story += section(
            "Places",
            table(
                ["Place", "Kind", "Coordinates", "Source"], pl_rows, [60, 30, 46, 42]
            ),
        )

    # --- avatar re-use + exposure ------------------------------------------------------
    av_rows = [
        [
            P(" = ".join(f"{p}/{h}" for p, h in m.get("accounts", []))),
            P(f"{m.get('distance', '')}/64"),
        ]
        for m in rep.get("avatar_matches", [])
    ]
    if av_rows:
        story += section(
            "Same profile picture",
            table(["Accounts", "Hash distance"], av_rows, [150, 28]),
        )
    found = rep.get("breaches") or []
    if found:
        shown, rest = found[:40], found[40:]

        def exposed_data(items):
            return Paragraph(
                ", ".join(
                    f'<font color="#b3263e">{_e(d)}</font>'
                    if exposure.is_sensitive(d)
                    else _e(d)
                    for d in items
                )
                or "not stated",
                cell,
            )

        years = _breach_years(rep)
        chart = [_year_chart(years, CW, REG), Spacer(1, 6)] if years else []
        flow = chart + table(
            ["Breach", "Date", "Records", "Exposed data"],
            [
                [
                    P(b["name"]),
                    P(_date(b["date"])),
                    P(f"{b['records']:,}" if b["records"] else "—"),
                    exposed_data(b["data"]),
                ]
                for b in shown
            ],
            [44, 22, 26, 86],
        )
        if rest:
            flow += [
                Paragraph(
                    f"{len(rest)} older breaches (details in the HTML and CSV exports): "
                    + _e(", ".join(f"{b['name']} {b['date'][:4]}" for b in rest)),
                    small,
                ),
                Spacer(1, 6),
            ]
        story += section("Data breaches", flow, len(found))
    infected = rep.get("stealers") or []
    if infected:
        story += section(
            "Infostealer infections",
            table(
                ["Date", "Computer", "System", "IP address", "Stolen logins"],
                [
                    [
                        P(c["date"] or "—"),
                        P(c["computer"] or "—"),
                        P(c["system"] or "—"),
                        P(c["ip"] or "—"),
                        P(str(c["services"])),
                    ]
                    for c in infected[:40]
                ],
                [22, 48, 56, 30, 22],
            ),
            len(infected),
        )
    other = [
        [P(r["source"]), P(", ".join(r.get("selectors", [])))]
        for r in rep.get("exposure", [])
        if not (r["source"] == "leaks" and found)
        and not (r["source"] == "hudsonrock" and infected)
    ]
    if other:
        story += section(
            "Other exposure", table(["Source", "Selectors"], other, [50, 128])
        )

    # --- timeline ---------------------------------------------------------------------
    events = _events(case)
    tl_rows = [
        [
            P(e["date"]),
            P(e["module"]),
            Paragraph(
                _e(e["action"])
                + (
                    f'<br/><font size="6.8" color="#5f6f7b">{_e(e["detail"][:160])}</font>'
                    if e["detail"]
                    else ""
                ),
                cell,
            ),
        ]
        for e in events[:120]
    ]
    if tl_rows:
        more = f", latest 120 of {len(events)}" if len(events) > 120 else ""
        story += section(
            f"Timeline (newest first{more})",
            table(["Date (UTC)", "Module", "Event"], tl_rows, [32, 26, 120]),
        )

    # --- module status --------------------------------------------------------------
    st_color = {"OK": "#0f8a5f", "Warning": "#a86b00", "Fail": "#b3263e"}
    st_rows = [
        [
            P(m),
            P(p),
            Paragraph(
                f'<font color="{st_color.get(st, "#5f6f7b")}"><b>{_e(st)}</b></font>',
                cell,
            ),
            P(reason[:180]),
        ]
        for m, p, st, reason in status_rows
    ]
    story += section(
        "Sources checked",
        table(["Module", "Selector", "Status", "Detail"], st_rows, [28, 44, 18, 88]),
    )
    story.append(Spacer(1, 6))
    story.append(
        Paragraph(
            f"Evidence SHA-256: {case.get('evidence_sha256', '')}. The hash covers every raw module result "
            "this report was built from; keep the JSON export to verify it. Public sources only.",
            small,
        )
    )

    buf = io.BytesIO()
    doc = Report(
        buf,
        pagesize=A4,
        leftMargin=M,
        rightMargin=M,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"OSINTToys report — {target}",
        author="OSINTToys",
        subject=f"{_KIND[network]} report",
    )
    doc.multiBuild(story, onFirstPage=cover, onLaterPages=inner)
    return buf.getvalue()


RENDER = {
    "json": to_json,
    "html": to_html,
    "pdf": to_pdf,
    "stix": to_stix,
    "graphml": to_graphml,
    "csv": to_csv,
}


def render(case: dict, fmt: str) -> bytes:
    if fmt not in RENDER:
        raise ValueError(f"unknown format {fmt!r} (use: {', '.join(RENDER)})")
    return RENDER[fmt](case)
