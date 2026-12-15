"""Domain and IP investigations: detection, parsing, safety, reports."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from factories import chain, exporter, netkit, pivots
from factories.identity import selector_type
from modules.crossref.crossref_tasks import correlate
from modules.domaininfo import domaininfo_tasks as dom
from modules.ipinfo import ipinfo_tasks as ipm

JS = Path(__file__).resolve().parents[2] / "tools" / "ui_build" / "osinttoys.js"
KINDS = {
    "acme.com": "domain",
    "https://Acme.com/": "domain",
    "mail.acme.com.tr": "domain",
    "acme.xn--p1ai": "domain",
    "8.8.8.8": "ip",
    "192.168.1.100": "ip",
    "2001:4860:4860::8888": "ip",
    "999.1.1.1": "username",
    "john.doe": "username",
    "@john.me": "username",
    "johndoe": "username",
    "john@acme.com": "email",
    "+90 532 123 45 67": "phone",
}


def _get(result, key):
    return next((x[key] for x in result if key in x), None)


@pytest.mark.parametrize(("value", "kind"), KINDS.items())
def test_selector_kinds(value, kind):
    assert selector_type(value) == kind


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_web_ui_agrees_with_the_backend():
    """kind() and the search form in osinttoys.js follow the same rules."""
    src = JS.read_text(encoding="utf-8")
    start, end = src.index("  var EMAIL = /"), src.index("  function emptyForm()")
    split = src.index("  function splitTerms("), src.index("  // Recent investigations")
    code = src[start:end] + src[split[0] : split[1]]
    code += (
        f"var v = {json.dumps(list(KINDS))};"
        "console.log(JSON.stringify({kinds: v.map(kind), tlds: Object.keys(TLDS),"
        " split: splitTerms('https://Acme.com/, @john, @john.me, 8.8.8.8')}));"
    )
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    data = json.loads(out.stdout)
    assert dict(zip(KINDS, data["kinds"], strict=True)) == KINDS
    assert set(data["tlds"]) == set(netkit.GENERIC_TLDS)
    assert data["split"] == ["acme.com", "john", "@john.me", "8.8.8.8"]


def test_pivot_rules_for_addresses():
    # digits and dots, but never a phone number
    assert pivots.canonical("104.20.23.154") == "104.20.23.154"
    assert pivots.worth_following("104.20.23.154")
    assert not pivots.worth_following("10.0.0.1")


def _done(module, param):
    return _result(module, param)


def _result(module, param, raw=None, profile=()):
    return [
        {"module": module},
        {"param": param},
        {"validation": "hard"},
        {"raw": raw if raw is not None else {"x": 1}},
        {"graphic": []},
        {"profile": list(profile)},
        {"timeline": []},
    ]


def test_chain_sends_domains_and_addresses_to_their_modules():
    mods = {t["module"] for t in chain.next_tasks(_done("search", "acme.com"))}
    assert {"domaininfo", "crosslinked"} <= mods and "maigret" not in mods
    assert chain.next_tasks(_done("search", "8.8.8.8")) == [
        {"module": "ipinfo", "param": "8.8.8.8"}
    ]
    assert {"module": "crossref", "param": "acme.com"} in chain.next_tasks(
        _done("domaininfo", "acme.com")
    )


def test_apex_and_dates():
    assert netkit.apex("a.b.acme.com.tr") == "acme.com.tr"
    assert netkit.apex("www.acme.io") == "acme.io"
    assert netkit.day("1998-Sep-21.") == "1998-09-21"
    assert netkit.day("2015-03-01T10:00:00Z") == "2015-03-01"
    assert netkit.day("soon") == ""


def test_whois_formats():
    tr = """** Domain Name: acme.com.tr

** Registrant:
Acme A.Ş.
Hidden upon user request

** Registrar:
NIC Handle\t\t: abc1
Organization Name\t: Kayit Ltd.

** Additional Info:
Created on..............: 1998-Sep-21.
Expires on..............: 2027-Sep-20.
"""
    rec = netkit.parse_whois(tr)
    assert rec["org"] == "Acme A.Ş." and rec["registrar"] == "Kayit Ltd."
    assert rec["events"] == {"registration": "1998-09-21", "expiration": "2027-09-20"}
    io = """Registrar WHOIS Server: whois.example.net
Creation Date: 2014-02-03T00:00:00Z
Registry Expiry Date: 2030-02-03T00:00:00Z
Registrar: Example Registrar
Registrant Organization: REDACTED FOR PRIVACY
Registrant Country: TR
"""
    rec = netkit.parse_whois(io)
    assert rec["org"] == "" and rec["country"] == "TR"
    assert rec["registrar"] == "Example Registrar"
    assert rec["events"]["expiration"] == "2030-02-03"


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"])
def test_private_hosts_are_never_opened(monkeypatch, address):
    monkeypatch.setattr(
        netkit.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (address, 0))]
    )

    def boom(*a, **k):
        raise AssertionError("request was sent")

    monkeypatch.setattr(netkit.requests, "get", boom)
    assert netkit.fetch_page("https://intranet.acme.com/") is None


def test_redirect_to_a_private_host_is_refused(monkeypatch):
    where = {"acme.com": "93.184.215.14", "evil.acme.com": "127.0.0.1"}
    monkeypatch.setattr(
        netkit.socket,
        "getaddrinfo",
        lambda host, *a, **k: [(0, 0, 0, "", (where[host], 0))],
    )
    sent = []

    class Resp:
        is_redirect = True
        headers = {"Location": "http://evil.acme.com/admin"}  # noqa: RUF012

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        netkit.requests, "get", lambda url, **k: sent.append(url) or Resp()
    )
    assert netkit.fetch_page("https://acme.com/") is None
    assert sent == ["https://acme.com/"]


PAGE = """<html><head><title>Acme &amp; Co</title>
<meta name="generator" content="WordPress 6.5"></head><body>
<a href="mailto:Sales@acme.com?subject=x">Mail</a> press@acme.com someone@other.org
<a href="tel:+90 212 345 67 89">Call</a>
<a href="https://twitter.com/acmehq">X</a> <a href="https://github.com/acme">Code</a>
<img src="/wp-content/a.png"></body></html>"""


def test_home_page_parsing():
    site = dom.parse_site(
        {"url": "https://acme.com/", "status": 200, "headers": {"Server": "nginx"}, "text": PAGE},
        "acme.com",
    )  # fmt: skip
    assert site["title"] == "Acme & Co" and site["server"] == "nginx"
    assert site["emails"] == ["sales@acme.com", "press@acme.com"]
    assert site["phones"] == ["+902123456789"]
    assert site["tech"][0] == "WordPress 6.5"
    assert {(s["platform"], s["handle"]) for s in site["socials"]} == {
        ("twitter", "acmehq"),
        ("github", "acme"),
    }


def _stub_domain(monkeypatch, **over):
    parts = {
        "registration": {
            "events": {"registration": "2015-03-01", "expiration": "2099-01-01"},
            "org": "Acme Ltd",
            "registrar": "Reg",
        },
        "dns_records": {
            "a": ["93.184.215.14", "93.184.215.15"],
            "mx": ["mx.acme.com"],
            "provider": "self-hosted / other",
            "spf": "v=spf1 +all",
            "dmarc": "",
            "ns": ["ns1.acme.com"],
        },
        "certificates": {
            "subdomains": ["vpn.acme.com"],
            "total": 1,
            "first_cert": "",
            "sources": [],
        },
        "website": dom.parse_site(
            {"url": "https://acme.com/", "status": 200, "headers": {}, "text": PAGE},
            "acme.com",
        ),
        "service_breaches": [
            {"name": "Acme", "date": "2020-01-01", "records": 5, "data": ["Passwords"]}
        ],
        "stolen_credentials": {"employees": 3, "users": 9, "third_parties": 0},
        **over,
    }
    for name, value in parts.items():
        monkeypatch.setattr(dom, name, lambda *_a, _v=value: _v)


def test_domain_module(monkeypatch):
    _stub_domain(monkeypatch)
    out = dom.t_domaininfo("acme.com", dev_mode=False)
    raw = _get(out, "raw")
    levels = [n["level"] for n in raw["notes"]]
    assert levels == sorted(levels, key=["high", "medium", "info"].index)
    text = " ".join(n["text"] for n in raw["notes"])
    assert "3 employee logins" in text and "No DMARC" in text and "+all" in text
    tasks = _get(out, "tasks")
    assert [t for t in tasks if t["module"] == "ipinfo"] == [
        {"module": "ipinfo", "param": "93.184.215.14"}  # same /24: once
    ]
    assert {"module": "github", "param": "acme"} in tasks


def test_mail_provider_lookup_follows_no_leads(monkeypatch):
    _stub_domain(monkeypatch)
    assert _get(dom.t_domaininfo("jane@acme.com", dev_mode=False), "tasks") is None


def test_unknown_domain_is_a_warning(monkeypatch):
    nothing = {"subdomains": [], "total": 0, "first_cert": "", "sources": []}
    _stub_domain(
        monkeypatch, registration={}, dns_records={}, certificates=nothing, website={},
        service_breaches=[], stolen_credentials={},
    )  # fmt: skip
    assert _get(dom.t_domaininfo("acme.com", dev_mode=False), "raw")[0]["status"] == (
        "Warning"
    )


def _stub_ip(monkeypatch, isp="Example Hosting"):
    parts = {
        "rdap": {"name": "EX-NET", "range": "", "country": "US", "org": "", "abuse": ""},
        "location": {
            "country": "United States", "region": "", "city": "Boston", "lat": 42.3,
            "lng": -71.0, "asn": 64500, "org": isp, "isp": isp, "timezone": "",
        },
        "services": {"ports": [443, 3389], "vulns": ["CVE-2020-0001"], "cpes": [], "hostnames": [], "tags": []},
        "reverse_dns": "host.example.net",
        "same_address": ["acme.com"],
        "tor_exit": False,
        "greynoise": {},
        "forum_spam": 0,
        "infections": [],
    }  # fmt: skip
    for name, value in parts.items():
        monkeypatch.setattr(ipm, name, lambda _ip, _v=value, _n=name: _v)


def test_ip_module(monkeypatch):
    _stub_ip(monkeypatch)
    out = ipm.t_ipinfo("93.184.215.14", dev_mode=False)
    raw = _get(out, "raw")
    assert "3389 RDP" in " ".join(n["text"] for n in raw["notes"])
    assert ["Open ports", "443 HTTPS, 3389 RDP"] in raw["facts"]
    assert any("geo" in p for p in _get(out, "profile"))


def test_shared_edge_is_not_the_target(monkeypatch):
    _stub_ip(monkeypatch, isp="Cloudflare, Inc.")
    out = ipm.t_ipinfo("104.20.23.154", dev_mode=False)
    raw = _get(out, "raw")
    assert raw["hosted"] == [] and raw["cdn"] == "Cloudflare"
    assert not any("geo" in p for p in _get(out, "profile"))


@pytest.mark.parametrize("ip", ["10.1.2.3", "127.0.0.1", "not-an-ip", "224.0.0.1"])
def test_ip_module_refuses(ip):
    assert _get(ipm.t_ipinfo(ip, dev_mode=False), "raw")[0]["status"] == "Warning"


def _case(monkeypatch, target="acme.com"):
    monkeypatch.setenv("OSINTTOYS_GEOCODE", "0")
    _stub_domain(monkeypatch)
    _stub_ip(monkeypatch)
    people = _result("crosslinked", "acme.com")
    people[4]["graphic"] = [{"lists": [{"title": "Jane Roe", "subtitle": "CTO", "url": "https://li/j"}]}]  # fmt: skip
    collected = {
        ("domaininfo", "acme.com"): dom.t_domaininfo("acme.com", dev_mode=False),
        ("ipinfo", "93.184.215.14"): ipm.t_ipinfo("93.184.215.14", dev_mode=False),
        ("crosslinked", "acme.com"): people,
    }
    return exporter.build_case(target, collected), collected


def test_network_report(monkeypatch):
    case, _ = _case(monkeypatch)
    assert [i["name"] for i in case["report"]["infrastructure"]] == [
        "acme.com",
        "93.184.215.14",
    ]
    figures = {label: n for n, label, _ in exporter._figures(case)}
    assert figures["subdomains"] == 1 and figures["open ports"] == 2
    assert figures["people"] == 1 and figures["known CVEs"] == 1
    page = exporter.to_html(case).decode()
    for text in (
        "Acme Ltd",
        "vpn.acme.com",
        "3389 RDP",
        "Jane Roe",
        "Domain and network",
    ):
        assert text in page
    csv = exporter.to_csv(case).decode()
    assert "subdomain,vpn.acme.com" in csv
    kinds = {o["type"] for o in json.loads(exporter.to_stix(case))["objects"]}
    assert {"domain-name", "ipv4-addr"} <= kinds
    assert b"has_subdomain" in exporter.to_graphml(case)
    pdf = exporter.to_pdf(case)
    assert pdf.startswith(b"%PDF") and b"/Outlines" in pdf


def test_employer_is_not_the_person(monkeypatch):
    """jane@acme.com: the company's accounts and phones are not Jane's."""
    _, collected = _case(monkeypatch)
    rep = correlate("jane@acme.com", collected)
    assert rep["accounts"] == [] and rep["employees"] == []
    assert "phone" not in rep["identity"] and "email" not in rep["identity"]
    assert [o["value"] for o in rep["identity"]["organization"]] == ["Acme Ltd"]


def test_about_page_credits_the_community():
    src = JS.read_text(encoding="utf-8")
    assert "https://www.linkedin.com/company/osintcommunity" in src
    assert not re.search(r"Version '|Developed by", src)


def test_one_broken_source_does_not_sink_the_module(monkeypatch):
    _stub_ip(monkeypatch)

    def broken(_ip):
        raise TypeError("unexpected answer")

    monkeypatch.setattr(ipm, "greynoise", broken)
    raw = _get(ipm.t_ipinfo("93.184.215.14", dev_mode=False), "raw")
    assert raw["reverse_dns"] == "host.example.net" and raw["greynoise"] == {}


def test_socials_need_the_whole_host_name():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parents[1] / "socmint_tools"))
    from _toolkit import find_socials

    text = "https://netflix.com/files https://nginx.com/releases https://x.com/acme"
    assert [(s["platform"], s["handle"]) for s in find_socials(text)] == [
        ("twitter", "acme")
    ]
    found = find_socials("http://www.twitter.com/acme http://mobile.twitter.com/beta")
    assert {s["handle"] for s in found} == {"acme", "beta"}


def test_event_dates_get_one_sortable_spelling():
    from factories.output_builder import event_date, tidy_timeline

    assert event_date("June 28, 2009") == "2009-06-28"
    assert event_date("21 April 2016 @ 08:58 UTC") == "2016-04-21 08:58:00"
    assert event_date("Thu, 22 Sep 2011 06:52:46 +0300") == "2011-09-22 03:52:46"
    assert event_date("2026-11-24T06:45:26+00:00") == "2026-11-24 06:45:26"
    for kept in ("2014", "2014-05", "2014-05-01", "May 2014", "1416787200", "", "soon"):
        assert event_date(kept) == kept
    total = [{"module": "x"}, {"timeline": [{"date": "June 28, 2009"}, {"a": 1}]}]
    tidy_timeline(total)
    assert total[1]["timeline"][0]["date"] == "2009-06-28"
