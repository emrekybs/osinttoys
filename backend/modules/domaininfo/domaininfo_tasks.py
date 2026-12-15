#!/usr/bin/env python
"""Domain profile: ownership, infrastructure, mail, website, exposure.

* Registration: RDAP, or WHOIS where the registry has no RDAP (.tr, .io …)
* DNS: addresses, mail provider, name servers, SPF / DMARC, verified services
* Subdomains: certificate transparency (crt.sh, Cert Spotter) and passive DNS
* Website: one ordinary view of the home page and security.txt: title,
  technology, contact addresses, linked social accounts
* Exposure: breaches of the service itself (XposedOrNot) and credentials for
  it found on infected computers (Hudson Rock)

No key needed and no port scanning or brute forcing. ``OSINTTOYS_DOMAIN_WEB=0``
skips the website view. Also runs by itself for e-mails whose domain is not a
free webmail provider; accounts and addresses are only followed when the
domain is what the analyst asked for.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from urllib.parse import unquote

import requests
from factories import netkit, pivots
from factories.identity import socials_to_profile, socials_to_tasks
from factories.links import profiles_in
from factories.output_builder import build_total, root_node
from factories.task_wrapper import module_task

LINK = "Domain"
MX_PROVIDERS = {
    "google.com": "Google Workspace",
    "googlemail.com": "Google Workspace",
    "outlook.com": "Microsoft 365",
    "protection.outlook.com": "Microsoft 365",
    "zoho": "Zoho Mail",
    "yandex": "Yandex 360",
    "protonmail.ch": "Proton Mail",
    "mailgun.org": "Mailgun",
    "secureserver.net": "GoDaddy",
    "mimecast.com": "Mimecast",
    "pphosted.com": "Proofpoint",
    "icloud.com": "iCloud+",
    "messagingengine.com": "Fastmail",
    "amazonaws.com": "Amazon SES",
}
# services prove domain ownership with a TXT record
TXT_SERVICES = {
    "google-site-verification": "Google",
    "ms=": "Microsoft 365",
    "facebook-domain-verification": "Facebook",
    "apple-domain-verification": "Apple",
    "atlassian-domain-verification": "Atlassian",
    "adobe-idp-site-verification": "Adobe",
    "docusign": "DocuSign",
    "stripe-verification": "Stripe",
    "zoom": "Zoom",
    "slack-domain-verification": "Slack",
    "dropbox-domain-verification": "Dropbox",
    "openai-domain-verification": "OpenAI",
    "notion-domain-verification": "Notion",
    "hubspot": "HubSpot",
    "mongodb-site-verification": "MongoDB",
    "miro-verification": "Miro",
    "canva-site-verification": "Canva",
    "yandex-verification": "Yandex",
    "pinterest-site-verification": "Pinterest",
    "tiktok": "TikTok",
    "teamviewer": "TeamViewer",
    "globalsign": "GlobalSign",
    "cisco-ci-domain-verification": "Cisco",
    "1password-site-verification": "1Password",
}
TECH = {
    "WordPress": r"wp-content|wp-includes",
    "Shopify": r"cdn\.shopify\.com",
    "Wix": r"static\.wixstatic\.com|wix-code",
    "Squarespace": r"static1\.squarespace\.com",
    "Webflow": r"assets(?:-global)?\.website-files\.com|data-wf-page",
    "Drupal": r"/sites/default/files|drupal-settings-json",
    "Joomla": r"/media/jui/|joomla!",
    "Magento": r"mage/cookies|Magento_",
    "PrestaShop": r"prestashop",
    "Next.js": r"/_next/static",
    "Nuxt": r"/_nuxt/",
    "Angular": r"ng-version=",
    "React": r"data-reactroot|react-dom",
    "Google Tag Manager": r"googletagmanager\.com",
    "Hotjar": r"static\.hotjar\.com",
    "HubSpot": r"js\.hs-scripts\.com",
    "Intercom": r"widget\.intercom\.io",
    "Cloudflare": r"cdn-cgi/|challenges\.cloudflare\.com",
}
EMAIL_IN_PAGE = re.compile(r"[a-z0-9._%+-]{1,64}@[a-z0-9.-]+\.[a-z]{2,24}", re.I)


def _domain(param: str) -> str:
    d = str(param or "").strip().lower().split("@")[-1]
    d = re.sub(r"^https?://", "", d)
    d = re.split(r"[/:?#]", d)[0].strip(".").removeprefix("www.")
    if not netkit.DOMAIN_RE.match(d) or netkit.is_ip(d):
        raise Exception(f"warn: '{param}' is not a domain or e-mail address")
    return d


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------
def rdap(domain: str) -> dict:
    data = netkit.get_json(f"https://rdap.org/domain/{domain}")
    if not isinstance(data, dict):
        return {}
    out = {
        "events": {},
        "registrar": "",
        "org": "",
        "country": "",
        "status": data.get("status") or [],
        "dnssec": (data.get("secureDNS") or {}).get("delegationSigned"),
        "source": "RDAP",
    }
    for ev in data.get("events") or []:
        if ev.get("eventAction") and ev.get("eventDate"):
            out["events"][ev["eventAction"]] = ev["eventDate"]
    for ent in data.get("entities") or []:
        roles = ent.get("roles") or []
        vcard = (ent.get("vcardArray") or [None, []])[1]
        fields = {f[0]: f[3] for f in vcard if isinstance(f, list) and len(f) > 3}
        if "registrar" in roles:
            out["registrar"] = fields.get("fn") or out["registrar"]
        if "registrant" in roles:
            org = str(fields.get("org") or fields.get("fn") or "")
            if org and not netkit.HIDDEN.search(org):
                out["org"] = org
            adr = fields.get("adr")
            if isinstance(adr, list) and adr and adr[-1]:
                out["country"] = str(adr[-1])
    return out


def registration(domain: str) -> dict:
    reg = rdap(domain)
    if reg.get("events"):
        return reg
    rec = netkit.whois(domain)
    return {**rec, "source": "WHOIS"} if rec else reg


def dns_records(domain: str) -> dict:
    out = {
        "a": [], "aaaa": [], "mx": [], "provider": "", "spf": "", "dmarc": "",
        "ns": [], "services": [], "caa": [],
    }  # fmt: skip
    try:
        import dns.resolver
    except ImportError:
        return out

    def q(name, rtype):
        res = dns.resolver.Resolver()
        res.lifetime = 6
        try:
            return [r.to_text() for r in res.resolve(name, rtype)]
        except Exception:
            return []

    wanted = [
        (domain, "A"), (domain, "AAAA"), (domain, "MX"), (domain, "NS"),
        (domain, "TXT"), (f"_dmarc.{domain}", "TXT"), (domain, "CAA"),
    ]  # fmt: skip
    with ThreadPoolExecutor(len(wanted)) as pool:
        a, aaaa, mx, ns, txt, dmarc, caa = pool.map(lambda w: q(*w), wanted)

    out["a"], out["aaaa"] = sorted(a), sorted(aaaa)
    mx.sort(key=lambda s: int(s.split()[0]) if s.split()[0].isdigit() else 99)
    # "0 ." is a null MX: the domain says it takes no mail
    out["mx"] = [h for h in (m.split()[-1].rstrip(".").lower() for m in mx) if h]
    for host in out["mx"]:
        for key, name in MX_PROVIDERS.items():
            if key in host:
                out["provider"] = name
                break
        if out["provider"]:
            break
    if out["mx"] and not out["provider"]:
        out["provider"] = "self-hosted / other"
    texts = [t.replace('" "', "").strip('"') for t in txt]
    out["spf"] = next((t for t in texts if t.lower().startswith("v=spf1")), "")
    out["dmarc"] = next((t.strip('"') for t in dmarc if "v=dmarc1" in t.lower()), "")
    for t in texts:
        for key, name in TXT_SERVICES.items():
            if t.lower().startswith(key) and name not in out["services"]:
                out["services"].append(name)
    out["ns"] = sorted(n.rstrip(".").lower() for n in ns)
    out["caa"] = caa
    return out


def certificates(domain: str, limit: int = 200) -> dict:
    """Subdomains from three public indexes; crt.sh alone is often down."""
    subs, first, sources = set(), "", []

    def add(name) -> bool:
        name = re.sub(r"^\*\.", "", str(name or "").strip().lower())
        if name.endswith("." + domain) and netkit.DOMAIN_RE.match(name):
            subs.add(name)
            return True
        return False

    def crtsh():
        return netkit.get_json(
            "https://crt.sh/",
            params={"q": f"%.{domain}", "output": "json"},
            timeout=40,
        )

    def spotter():
        return netkit.get_json(
            "https://api.certspotter.com/v1/issuances",
            params={
                "domain": domain,
                "include_subdomains": "true",
                "expand": "dns_names",
            },
        )

    def passive():
        try:
            r = requests.get(
                "https://api.hackertarget.com/hostsearch/",
                params={"q": domain},
                timeout=netkit.TIMEOUT,
            )
            return r.text if r.status_code == 200 else ""
        except requests.RequestException:
            return ""

    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(f) for f in (crtsh, spotter, passive)]
        crt, spot, hosts = (j.result() for j in jobs)

    dates = []
    for row in crt if isinstance(crt, list) else []:
        if isinstance(row, dict):
            for name in str(row.get("name_value") or "").splitlines():
                add(name)
            dates.append(str(row.get("not_before") or ""))
    if crt:
        sources.append("crt.sh")
    for row in spot if isinstance(spot, list) else []:
        if isinstance(row, dict) and row.get("dns_names"):
            for name in row["dns_names"]:
                add(name)
            dates.append(str(row.get("not_before") or ""))
            if "Cert Spotter" not in sources:
                sources.append("Cert Spotter")
    if isinstance(hosts, str):
        found = [add(line.split(",")[0]) for line in hosts.splitlines()]
        if any(found):
            sources.append("HackerTarget")
    # only crt.sh keeps expired certificates, so only it knows the first one
    if crt:
        first = min((d for d in dates if d), default="")
    return {
        "subdomains": sorted(subs)[:limit],
        "total": len(subs),
        "first_cert": first,
        "sources": sources,
    }


def parse_site(page: dict, domain: str) -> dict:
    """What the home page says about its owner."""
    text, headers = page["text"], {k.lower(): v for k, v in page["headers"].items()}

    def find(rx):
        m = re.search(rx, text, re.I | re.S)
        return re.sub(r"\s+", " ", html.unescape(m.group(1))).strip() if m else ""

    links = [
        html.unescape(u) for u in re.findall(r"""href\s*=\s*["']([^"']+)""", text, re.I)
    ]
    mails = [
        unquote(u[7:].split("?")[0]) for u in links if u.lower().startswith("mailto:")
    ]
    mails += [
        m for m in EMAIL_IN_PAGE.findall(html.unescape(text))
        if m.lower().endswith("@" + domain)
    ]  # fmt: skip
    phones = []
    for u in links:
        if u.lower().startswith("tel:"):
            from factories.identity import normalize_phone

            e164 = normalize_phone(unquote(u[4:]))
            if e164 and e164 not in phones:
                phones.append(e164)
    tech = [name for name, rx in TECH.items() if re.search(rx, text, re.I)]
    generator = find(r"""<meta[^>]+name=["']generator["'][^>]+content=["']([^"']+)""")
    if generator:
        tech = [
            generator[:60],
            *(t for t in tech if t.lower() not in generator.lower()),
        ]
    powered = headers.get("x-powered-by", "")
    return {
        "url": page["url"],
        "status": page["status"],
        "title": find(r"<title[^>]*>(.*?)</title>")[:200],
        "description": find(
            r"""<meta[^>]+name=["']description["'][^>]+content=["']([^"']+)"""
        )[:300],
        "server": ", ".join(x for x in (headers.get("server", ""), powered) if x)[:100],
        "tech": tech,
        "hsts": "strict-transport-security" in headers,
        "emails": [
            m for m in dict.fromkeys(x.strip().lower() for x in mails)
            if EMAIL_IN_PAGE.fullmatch(m)
        ][:10],
        "phones": phones[:5],
        "socials": [
            {"platform": p, "handle": h, "url": _profile_url(links, p, h)}
            for p, h in profiles_in([u for u in links if u.lower().startswith("http")])
        ][:12],
    }  # fmt: skip


def _profile_url(links: list[str], platform: str, handle: str) -> str:
    for u in links:
        if profiles_in([u]) == [(platform, handle)]:
            return u
    return ""


def website(domain: str) -> dict:
    if os.environ.get("OSINTTOYS_DOMAIN_WEB", "1") == "0":
        return {}
    page = netkit.fetch_page(f"https://{domain}/") or netkit.fetch_page(
        f"http://{domain}/"
    )
    if not page:
        return {}
    site = parse_site(page, domain)
    sec = netkit.fetch_page(f"https://{domain}/.well-known/security.txt")
    site["security_txt"] = ""
    if sec and sec["status"] == 200:
        m = re.search(r"^Contact:\s*(\S+)", sec["text"][:5000], re.I | re.M)
        site["security_txt"] = m.group(1)[:120] if m else ""
    return site


def service_breaches(domain: str) -> list[dict]:
    data = netkit.get_json(
        "https://api.xposedornot.com/v1/breaches", params={"domain": domain}
    )
    rows = data.get("exposedBreaches") if isinstance(data, dict) else None
    return [
        {
            "name": str(b.get("breachID") or domain),
            "date": str(b.get("breachedDate") or "")[:10],
            "records": int(b.get("exposedRecords") or 0),
            "data": [str(x) for x in b.get("exposedData") or []],
        }
        for b in rows or []
        if isinstance(b, dict)
    ]


def stolen_credentials(domain: str) -> dict:
    data = netkit.get_json(
        "https://cavalier.hudsonrock.com/api/json/v2/osint-tools/search-by-domain",
        params={"domain": domain},
    )
    if not isinstance(data, dict):
        return {}
    out = {k: int(data.get(k) or 0) for k in ("employees", "users", "third_parties")}
    return out if any(out.values()) else {}


# ---------------------------------------------------------------------------
# Assessment
# ---------------------------------------------------------------------------
def assess(domain: str, reg: dict, dns_info: dict, site: dict, stolen: dict) -> list:
    """What an analyst would point out, worst first: ``{level, text}``."""
    out = []

    def note(level, text):
        out.append({"level": level, "text": text})

    if stolen.get("employees"):
        note(
            "high",
            f"{stolen['employees']:,} employee logins found on computers infected "
            "by infostealers",
        )
    created = netkit.day((reg.get("events") or {}).get("registration"))
    age = netkit.days_from_now(created)
    if age is not None and -90 <= age <= 0:
        note("high", f"Registered only {-age} days ago, typical of phishing domains")
    left = netkit.days_from_now(netkit.day((reg.get("events") or {}).get("expiration")))
    if left is not None and left < 0:
        note("high", "The registration has expired")
    elif left is not None and left <= 30:
        note("medium", f"The registration expires in {left} days")
    if dns_info.get("a") or dns_info.get("mx"):
        policy = re.search(r"\bp\s*=\s*(\w+)", dns_info.get("dmarc", ""), re.I)
        if not policy:
            note("medium", "No DMARC policy: mail can be forged in its name")
        elif policy.group(1).lower() == "none":
            note("medium", "DMARC only monitors (p=none): forged mail is not blocked")
        spf = dns_info.get("spf", "")
        if not spf:
            note("medium", "No SPF record")
        elif re.search(r"\s\+?all\b", spf):
            note("high", "SPF allows any server to send (+all)")
    if site and site["url"].startswith("http://"):
        note("medium", "The website does not use HTTPS")
    if stolen.get("users"):
        note("info", f"{stolen['users']:,} customer logins found on infected computers")
    order = {"high": 0, "medium": 1, "info": 2}
    return sorted(out, key=lambda n: order[n["level"]])


@module_task(module_name="domaininfo", dev_mode_sleep=3)
def p_domaininfo(param):
    domain = _domain(param)
    top = netkit.apex(domain)
    with ThreadPoolExecutor(6) as pool:
        jobs = [
            pool.submit(registration, top),
            pool.submit(dns_records, domain),
            pool.submit(certificates, domain),
            pool.submit(website, domain),
            pool.submit(service_breaches, top),
            pool.submit(stolen_credentials, top),
        ]
        no_certs = {"subdomains": [], "total": 0, "first_cert": "", "sources": []}
        empty = ({}, {}, no_certs, {}, [], {})
        reg, dns_info, certs, site, hacked, stolen = map(netkit.settled, jobs, empty)
    has_dns = any(dns_info.get(k) for k in ("a", "aaaa", "mx", "ns"))
    if not reg and not has_dns and not certs["total"]:
        raise Exception(f"warn: No public data for {domain}")

    events = reg.get("events") or {}
    created = netkit.day(events.get("registration"))
    expires = netkit.day(events.get("expiration"))
    notes = assess(domain, reg, dns_info, site, stolen)
    subs = certs["subdomains"]
    spf, dmarc = dns_info.get("spf", ""), dns_info.get("dmarc", "")

    def listed(values, n=4):
        more = f" +{len(values) - n}" if len(values) > n else ""
        return ", ".join(values[:n]) + more

    facts = [
        ("org", "Registrant", reg.get("org"), "fas fa-building"),
        ("country", "Registrant country", reg.get("country"), "fas fa-flag"),
        ("registrar", "Registrar", reg.get("registrar"), "fas fa-id-card"),
        ("created", "Registered", created, "fas fa-calendar-plus"),
        ("expires", "Expires", expires, "fas fa-calendar-times"),
        ("ip", "Addresses", listed([*dns_info.get("a", []), *dns_info.get("aaaa", [])], 6), "fas fa-server"),
        ("ns", "Name servers", listed(dns_info.get("ns", [])), "fas fa-network-wired"),
        ("mail", "Mail provider", dns_info.get("provider"), "fas fa-envelope"),
        ("mx", "Mail servers", listed(dns_info.get("mx", []), 3), "fas fa-server"),
        ("spf", "SPF", spf[:160], "fas fa-shield-alt"),
        ("dmarc", "DMARC", dmarc[:160], "fas fa-shield-alt"),
        ("services", "Verified services", listed(dns_info.get("services", []), 12), "fas fa-check-circle"),
        ("title", "Website", site.get("title") or site.get("url"), "fas fa-window-maximize"),
        ("server", "Web server", site.get("server"), "fas fa-server"),
        ("tech", "Technology", listed(site.get("tech", []), 8), "fas fa-code"),
        ("contact", "Contact e-mails", listed(site.get("emails", []), 5), "fas fa-at"),
        ("phone", "Phones", listed(site.get("phones", []), 5), "fas fa-phone"),
        ("sectxt", "Security contact", site.get("security_txt"), "fas fa-user-shield"),
        ("certs", "Subdomains", f"{certs['total']:,} found" if certs["total"] else "", "fas fa-certificate"),
        ("firstcert", "First certificate", netkit.day(certs["first_cert"]), "fas fa-certificate"),
    ]  # fmt: skip
    gather = [
        root_node(
            LINK,
            domain,
            "fas fa-globe",
            reg.get("org") or dns_info.get("provider") or "domain",
        )
    ]

    def node(key, title, value, icon, link=""):
        if value:
            gather.append(
                {
                    "name-node": f"DOM-{key}",
                    "title": title,
                    "subtitle": str(value),
                    "icon": icon,
                    "link": LINK,
                    **({"help": link} if link else {}),
                }
            )

    for i, n in enumerate(notes):
        icon = (
            "fas fa-info-circle"
            if n["level"] == "info"
            else "fas fa-exclamation-triangle"
        )
        node(f"note-{i}", n["text"], n["level"], icon)
    for key, title, value, icon in facts:
        node(key, title, value, icon, site.get("url", "") if key == "title" else "")
    for i, b in enumerate(hacked):
        node(
            f"breach-{i}",
            f"Breached: {b['name']}",
            f"{b['date'][:4]} · {b['records']:,} records · {', '.join(b['data'][:5])}",
            "fas fa-skull-crossbones",
        )
    for i, s in enumerate(site.get("socials", [])):
        node(
            f"soc-{i}", s["platform"].title(), s["handle"], "fas fa-share-alt", s["url"]
        )
    for i, sub in enumerate(subs[:15]):
        node(f"sub-{i}", sub, "subdomain", "fas fa-sitemap", f"https://{sub}")

    profile = []
    if reg.get("org"):
        profile.append({"organization": reg["org"]})
    if reg.get("country"):
        profile.append({"location": reg["country"]})
    profile.append({"url": f"https://{domain}"})
    social = socials_to_profile(site.get("socials", []), "domaininfo")
    if social:
        profile.append({"social": social})
    profile += [{"email": m} for m in site.get("emails", [])]
    profile += [{"phone": p} for p in site.get("phones", [])]

    timeline = []
    for date, action in (
        (created, f"Domain : {domain} registered"),
        (netkit.day(certs["first_cert"]), f"Domain : first certificate for {domain}"),
        *((b["date"], f"Domain : {b['name']} breached") for b in hacked),
    ):
        if date:
            timeline.append({"date": date, "action": action, "icon": "fa-globe"})

    # follow leads only when the domain itself is under investigation: the
    # employer's accounts say nothing about the owner of one mailbox there
    tasks = []
    if pivots.depth_of(param) == 0 and "@" not in str(param):
        nets = {ip.rsplit(".", 1)[0]: ip for ip in reversed(dns_info.get("a", []))}
        tasks = [{"module": "ipinfo", "param": ip} for ip in list(nets.values())[:3]]
        tasks += socials_to_tasks(site.get("socials", []))

    return build_total(
        module="domaininfo",
        param=domain,
        validation="hard",
        raw={
            "domain": domain,
            "rdap": reg,
            "dns": dns_info,
            "certificates": certs,
            "website": site,
            "service_breaches": hacked,
            "stolen_credentials": stolen,
            "notes": notes,
            "facts": [[title, str(value)] for _, title, value, _ in facts if value],
            "checked": datetime.now(UTC).isoformat(timespec="seconds"),
        },
        graphic=[{"domaininfo": gather}],
        profile=profile,
        timeline=timeline,
        tasks=tasks,
    )


t_domaininfo = p_domaininfo

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("domain")
    print(json.dumps(t_domaininfo(ap.parse_args().domain, dev_mode=False), indent=2))
