#!/usr/bin/env python
"""IP address profile: who runs it, where it is, what it exposes.

* Network: RDAP (range, holder, abuse contact) and ipwho.is (ASN, provider,
  approximate location)
* Services: Shodan InternetDB (open ports, software, known CVEs), read from its
  index: the address itself is never contacted
* Names: reverse DNS and other sites on the same address (HackerTarget)
* Reputation: Tor exit list, GreyNoise, StopForumSpam, Hudson Rock infections

No key needed.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import requests
from factories import netkit
from factories.output_builder import build_total, root_node
from factories.task_wrapper import module_task

LINK = "IP address"
# shared edges: whatever else is hosted there has nothing to do with the target
CDN = re.compile(
    r"cloudflare|akamai|fastly|edgecast|edgio|cloudfront|incapsula|imperva|"
    r"sucuri|bunnyway|stackpath|cdn77|vercel|netlify",
    re.I,
)
PORTS = {
    21: "FTP", 22: "SSH", 23: "Telnet", 25: "SMTP", 53: "DNS", 80: "HTTP",
    110: "POP3", 111: "RPC", 135: "MS RPC", 139: "NetBIOS", 143: "IMAP",
    161: "SNMP", 389: "LDAP", 443: "HTTPS", 445: "SMB", 465: "SMTPS",
    587: "SMTP", 993: "IMAPS", 995: "POP3S", 1433: "MS SQL", 1521: "Oracle",
    1723: "PPTP", 2082: "cPanel", 2083: "cPanel", 2375: "Docker", 3306: "MySQL",
    3389: "RDP", 5432: "PostgreSQL", 5900: "VNC", 5985: "WinRM", 6379: "Redis",
    8080: "HTTP", 8443: "HTTPS", 9200: "Elasticsearch", 11211: "Memcached",
    27017: "MongoDB",
}  # fmt: skip
# services nobody should reach from the internet
RISKY = {
    23, 135, 139, 445, 1433, 1521, 2375, 3306, 3389, 5432, 5900, 5985, 6379,
    9200, 11211, 27017,
}  # fmt: skip


def rdap(ip: str) -> dict:
    data = netkit.get_json(f"https://rdap.org/ip/{ip}")
    if not isinstance(data, dict):
        return {}
    out = {
        "name": str(data.get("name") or ""),
        "range": "",
        "country": str(data.get("country") or ""),
        "org": "",
        "abuse": "",
    }
    if data.get("startAddress") and data.get("endAddress"):
        out["range"] = f"{data['startAddress']} - {data['endAddress']}"

    def walk(entities):
        for ent in entities or []:
            vcard = (ent.get("vcardArray") or [None, []])[1]
            fields = {f[0]: f[3] for f in vcard if isinstance(f, list) and len(f) > 3}
            roles = ent.get("roles") or []
            # "MNT-…" is the name of a database object, not of a company
            name = str(fields.get("org") or fields.get("fn") or "")
            person = fields.get("kind") == "individual"
            company = name and not person and not re.match(r"mnt-|.*-mnt$", name, re.I)
            if "registrant" in roles and company and not out["org"]:
                out["org"] = name
            if "abuse" in roles and fields.get("email") and not out["abuse"]:
                out["abuse"] = str(fields["email"])
            walk(ent.get("entities"))

    walk(data.get("entities"))
    return out


def location(ip: str) -> dict:
    data = netkit.get_json(f"https://ipwho.is/{ip}")
    if not isinstance(data, dict) or not data.get("success"):
        return {}
    net = data.get("connection") or {}
    return {
        "country": data.get("country") or "",
        "region": data.get("region") or "",
        "city": data.get("city") or "",
        "lat": data.get("latitude"),
        "lng": data.get("longitude"),
        "asn": net.get("asn") or "",
        "org": net.get("org") or "",
        "isp": net.get("isp") or "",
        "timezone": (data.get("timezone") or {}).get("id") or "",
    }


def services(ip: str) -> dict:
    data = netkit.get_json(f"https://internetdb.shodan.io/{ip}")
    if not isinstance(data, dict):
        return {}
    return {
        k: data.get(k) or [] for k in ("ports", "vulns", "cpes", "hostnames", "tags")
    }


def reverse_dns(ip: str) -> str:
    try:
        import dns.resolver
        import dns.reversename

        res = dns.resolver.Resolver()
        res.lifetime = 6
        return res.resolve(dns.reversename.from_address(ip), "PTR")[0].to_text()[:-1]
    except Exception:
        pass
    try:
        return socket.gethostbyaddr(ip)[0]
    except OSError:
        return ""


def same_address(ip: str) -> list[str]:
    try:
        r = requests.get(
            "https://api.hackertarget.com/reverseiplookup/",
            params={"q": ip},
            timeout=netkit.TIMEOUT,
        )
        lines = r.text.splitlines() if r.status_code == 200 else []
    except requests.RequestException:
        return []
    # errors come back as a sentence, names never contain a space
    names = [
        x.strip().lower() for x in lines if netkit.DOMAIN_RE.match(x.strip().lower())
    ]
    names = [n for n in names if not n.endswith(".arpa")]  # reverse zones
    return [n for n in names if not (n.startswith("www.") and n[4:] in names)]


def tor_exit(ip: str) -> bool:
    try:
        r = requests.get(
            "https://check.torproject.org/torbulkexitlist", timeout=netkit.TIMEOUT
        )
        return r.status_code == 200 and ip in r.text.split()
    except requests.RequestException:
        return False


def greynoise(ip: str) -> dict:
    data = netkit.get_json(f"https://api.greynoise.io/v3/community/{ip}")
    if not isinstance(data, dict):
        return {}
    return {
        "noise": bool(data.get("noise")),
        "classification": str(data.get("classification") or ""),
        "name": str(data.get("name") or ""),
        "last_seen": str(data.get("last_seen") or ""),
    }


def forum_spam(ip: str) -> int:
    data = netkit.get_json(f"https://api.stopforumspam.org/api?ip={ip}&json")
    try:
        return int(data["ip"]["frequency"])
    except (TypeError, KeyError, ValueError):
        return 0


def infections(ip: str) -> list[dict]:
    data = netkit.get_json(
        "https://cavalier.hudsonrock.com/api/json/v2/osint-tools/search-by-ip",
        params={"ip": ip},
    )
    rows = data.get("stealers") if isinstance(data, dict) else None
    return [
        {
            "date": str(s.get("date_compromised") or "")[:10],
            "computer": str(s.get("computer_name") or ""),
        }
        for s in rows or []
        if isinstance(s, dict)
    ]


def port_label(port: int) -> str:
    return f"{port} {PORTS[port]}" if port in PORTS else str(port)


def assess(info: dict) -> list[dict]:
    out = []

    def note(level, text):
        out.append({"level": level, "text": text})

    ports = info["services"].get("ports") or []
    risky = [port_label(p) for p in ports if p in RISKY]
    cves = info["services"].get("vulns") or []
    if cves:
        note(
            "high", f"{len(cves)} known vulnerabilities reported by Shodan (unverified)"
        )
    if risky:
        note("high", f"Exposed to the internet: {', '.join(risky)}")
    if info["tor_exit"]:
        note("high", "Tor exit node: activity from it can belong to anyone")
    noise = info["greynoise"]
    if noise.get("classification") == "malicious":
        note("high", "Seen attacking the internet (GreyNoise)")
    elif noise.get("noise"):
        note("medium", "Scans the internet (GreyNoise)")
    if info["forum_spam"]:
        note("medium", f"Reported {info['forum_spam']:,} times for forum spam")
    if info["infections"] and not info["cdn"]:
        n = len(info["infections"])
        note("medium", f"{n} infostealer infection{'s' * (n != 1)} behind it")
    if info["cdn"]:
        note(
            "info", f"Shared edge of {info['cdn']}: the real server is hidden behind it"
        )
    return out


@module_task(module_name="ipinfo", dev_mode_sleep=2)
def p_ipinfo(param):
    ip = str(param or "").strip()
    if not netkit.is_ip(ip):
        raise Exception(f"warn: '{param}' is not an IP address")
    if not netkit.is_public_ip(ip):
        raise Exception(f"warn: {ip} is a private or reserved address")
    ip = str(ipaddress.ip_address(ip))
    checks = (
        rdap, location, services, reverse_dns, same_address, tor_exit, greynoise,
        forum_spam, infections,
    )  # fmt: skip
    with ThreadPoolExecutor(len(checks)) as pool:
        jobs = [pool.submit(f, ip) for f in checks]
        empty = ({}, {}, {}, "", [], False, {}, 0, [])
        reg, geo, svc, ptr, shared, tor, noise, spam, sick = map(
            netkit.settled, jobs, empty
        )
    if not any((reg, geo, svc, ptr)):
        raise Exception(f"warn: No source answered for {ip}")

    holder = geo.get("isp") or geo.get("org") or reg.get("org") or reg.get("name") or ""
    edge = CDN.search(" ".join([holder, reg.get("org", ""), geo.get("org", "")]))
    cdn = edge.group(0).title() if edge else ""
    info = {
        "ip": ip,
        "network": reg,
        "location": geo,
        "services": svc,
        "reverse_dns": ptr,
        "hosted": [] if cdn else shared,
        "tor_exit": tor,
        "greynoise": noise,
        "forum_spam": spam,
        "infections": sick,
        "cdn": cdn,
    }
    notes = assess(info)
    place = ", ".join(
        dict.fromkeys(
            x for x in (geo.get("city"), geo.get("region"), geo.get("country")) if x
        )
    )
    ports = sorted(svc.get("ports") or [])
    hosted = info["hosted"]
    facts = [
        ("holder", "Provider", holder, "fas fa-building"),
        ("asn", "ASN", f"AS{geo['asn']}" if geo.get("asn") else "", "fas fa-network-wired"),
        ("net", "Network", " · ".join(x for x in (reg.get("name"), reg.get("range")) if x), "fas fa-sitemap"),
        ("owner", "Network holder", reg.get("org") if reg.get("org") != holder else "", "fas fa-id-card"),
        ("abuse", "Abuse contact", reg.get("abuse"), "fas fa-envelope"),
        ("geo", "Location (approximate)", place, "fas fa-map-marker-alt"),
        ("ptr", "Reverse DNS", ptr, "fas fa-exchange-alt"),
        ("ports", "Open ports", ", ".join(port_label(p) for p in ports[:20]), "fas fa-door-open"),
        ("soft", "Software", ", ".join(c.split(":", 2)[-1].replace(":", " ") for c in (svc.get("cpes") or [])[:8]), "fas fa-code"),
        ("cve", "Known CVEs", ", ".join((svc.get("vulns") or [])[:12]), "fas fa-bug"),
        ("hosted", "Sites on this address", ", ".join(hosted[:8]) + (f" +{len(hosted) - 8}" if len(hosted) > 8 else ""), "fas fa-globe"),
    ]  # fmt: skip
    gather = [root_node(LINK, ip, "fas fa-server", holder)]
    for i, n in enumerate(notes):
        gather.append(
            {
                "name-node": f"IP-note-{i}",
                "title": n["text"],
                "subtitle": n["level"],
                "icon": "fas fa-info-circle"
                if n["level"] == "info"
                else "fas fa-exclamation-triangle",
                "link": LINK,
            }
        )
    for key, title, value, icon in facts:
        if value:
            gather.append(
                {
                    "name-node": f"IP-{key}",
                    "title": title,
                    "subtitle": value,
                    "icon": icon,
                    "link": LINK,
                }
            )
    profile = []
    if holder:
        profile.append({"organization": holder})
    if geo.get("lat") is not None and geo.get("lng") is not None and not cdn:
        profile.append(
            {
                "geo": {
                    "Caption": ip,
                    "Accessibility": "IP address, approximate",
                    "Latitude": geo["lat"],
                    "Longitude": geo["lng"],
                    "Name": place,
                    "Time": "",
                }
            }
        )
    return build_total(
        module="ipinfo",
        param=ip,
        validation="hard",
        raw={
            **info,
            "notes": notes,
            "facts": [[title, value] for _, title, value, _ in facts if value],
            "checked": datetime.now(UTC).isoformat(timespec="seconds"),
        },
        graphic=[{"ipinfo": gather}],
        profile=profile,
        timeline=[],
    )


t_ipinfo = p_ipinfo

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ip")
    print(json.dumps(t_ipinfo(ap.parse_args().ip, dev_mode=False), indent=2))
