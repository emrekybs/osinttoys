#!/usr/bin/env python
"""Build the OSINTToys web UI from the upstream compiled Angular bundle.

    python tools/ui_build/patch.py <extracted-frontend-dir>

The result is committed as backend/frontend_dist; this script is a
maintenance tool and is not shipped in the Python package. The anchors below
necessarily quote the upstream bundle's own strings; the final rebrand pass
renames every upstream identifier (component tags, CSS variables, labels,
links) so nothing of the upstream name survives in the built UI.

What it does (idempotent — every step checks whether it is already applied):
  * swaps logo / favicon assets, adds the self-hosted fonts
  * injects osinttoys.css (theme) and osinttoys.js (splash, dashboard, selector
    auto-detect + identity modules) into index.html, plus the splash markup
  * re-colours hard-coded cyan/green/ice blue of older themes in every bundle
    file to the OSINTToys palette (navy, orange, cream)
  * applies anchored string patches to the compiled bundle:
      - quick search accepts e-mail, username, phone or wallet
      - advanced search fires the identity modules (and shows their toggles)
      - footer reads "Powered by" (+ the OSINT Community logo, from CSS),
        new sidebar (icons + names)
      - the layout hands its search service to window.__otSearch

Every anchor must match exactly once; a non-matching anchor (different
upstream build) is reported and skipped instead of corrupting the bundle.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARKER = ".osinttoys-patched"

ORANGE, INK, GREEN = "f27a1a", "0b1324", "3cc58a"  # logo orange + navy ink

COLOR_MAP = [
    # upstream neon cyan becomes the logo orange
    (re.compile(r"05fcfc", re.I), ORANGE),
    (re.compile(r"rgba\(\s*5\s*,\s*252\s*,\s*252\s*,"), "rgba(242, 122, 26,"),
    (re.compile(r"rgb\(\s*5\s*,\s*252\s*,\s*252\s*\)"), "rgb(242, 122, 26)"),
    (re.compile(r"#00fbff", re.I), "#" + ORANGE),  # graph labels
    # graph nodes / bubbles: orange, deep orange, slate
    (re.compile(r"rgba\((?:0,204,204|63,178,226),"), "rgba(242,122,26,"),
    (re.compile(r"rgba\((?:0,153,170|47,138,186),"), "rgba(196,96,16,"),
    (re.compile(r"rgba\((?:0,102,114|31,92,126),"), "rgba(58,80,128,"),
    # neon green secondary ("found", "low risk", "hard validation") -> calm green
    (re.compile(r"00f9a6", re.I), GREEN),
    (re.compile(r"rgba\(\s*0\s*,\s*249\s*,\s*166\s*,"), "rgba(60, 197, 138,"),
    (re.compile(r"00b377", re.I), "2fa673"),
    # page colour behind everything
    (re.compile(r"#(?:016565|0b1118|000c0c)\b", re.I), "#" + INK),
]

# Applied last to every bundle file: upstream names -> OSINTToys.
REBRAND = [
    (re.compile(r"iKy-Logo\.png"), "logo.png"),
    (
        re.compile(r"https://gitlab\.com/kennbroorg/iKy/-/wikis/APIs/ApiKeys-get"),
        "https://github.com/osintcommunity/osinttoys#api-keys",
    ),
    (
        re.compile(
            r"https?://(?:www\.)?(?:github\.com|gitlab\.com|twitter\.com|"
            r"instagram\.com|vimeo\.com)/(?:kennbroorg|user85580359)[^\"'\s)`]*"
        ),
        "#",
    ),
    (re.compile(r"--iky-"), "--ott-"),
    (re.compile(r"\biky-"), "ott-"),
    (re.compile(r"\.iky-"), ".ott-"),
    (re.compile(r"ikyTooltip"), "ottTooltip"),
    (re.compile(r"ikyTheme"), "ottTheme"),
    (re.compile(r"IkyMap"), "OttMap"),
    (re.compile(r'"iKy"'), '"auto"'),
    (re.compile(r"\biKy\b"), "OSINTToys"),
]


def rebrand(text: str) -> str:
    for rx, new in REBRAND:
        text = rx.sub(new, text)
    return _strip_upstream_home(text)


def _empty_array(text: str, key: str) -> str:
    """``key=[ ... ]`` -> ``key=[]`` (bracket-matched, strings respected)."""
    start = text.find(key + "=[")
    if start < 0 or text.startswith(key + "=[]", start):
        return text
    i = start + len(key) + 1
    depth, quote = 0, ""
    for j in range(i, len(text)):
        c = text[j]
        if quote:
            if c == "\\":
                continue
            if c == quote and text[j - 1] != "\\":
                quote = ""
        elif c in "\"'`":
            quote = c
        elif c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return text[: i + 1] + text[j:]
    return text


def _strip_upstream_home(text: str) -> str:
    """The old home page carried the upstream author's disclaimer,
    contributor list and project links. The page is replaced by the
    dashboard (osinttoys.js); this removes their content from the bundle."""
    if "contributors=[" not in text:
        return text
    for key in ("contributors", "projects", "accounts"):
        text = _empty_array(text, key)
    # disclaimer paragraphs + signature (the panel itself is hidden)
    text = re.sub(
        r'(r\(\d+,)"(?:Keep in mind that this software|We won\'t refund|'
        r'Do not use the tool if|By the way, for those)[^"]*"',
        r'\1""',
        text,
    )
    text = re.sub(
        r"(r\(\d+,)(['\"`])(?:Anyone who contributes|Consider that all the information)"
        r".*?\2",
        r'\1""',
        text,
        flags=re.S,
    )
    return re.sub(r'(r\(\d+,)"KennBro"', r'\1""', text)


EMAIL_TOGGLES = (
    ',{id:"userscanner",label:"User-Scanner",icon:"fas fa-user-check"}'
    ',{id:"emailreg",label:"E-mail registrations",icon:"fas fa-envelope-open-text"}'
    ',{id:"gravatar",label:"Gravatar",icon:"fas fa-user-circle"}'
    ',{id:"pgp",label:"PGP keys",icon:"fas fa-key"}'
    ',{id:"ahmia",label:"Ahmia (.onion)",icon:"fas fa-mask"}'
    ',{id:"darkweb",label:"Dark web",icon:"fas fa-spider"}'
)
USERNAME_TOGGLES = (
    ',{id:"maigret",label:"Maigret",icon:"fas fa-user-astronaut"}'
    ',{id:"whatsmyname",label:"WhatsMyName",icon:"fas fa-id-badge"}'
    ',{id:"userscanner",label:"User-Scanner",icon:"fas fa-user-check"}'
    ',{id:"darksherlock",label:"Dark-Sherlock",icon:"fas fa-user-secret"}'
    ',{id:"telegram",label:"Telegram",icon:"fab fa-telegram"}'
    ',{id:"snapchat",label:"Snapchat",icon:"fab fa-snapchat"}'
    ',{id:"steam",label:"Steam",icon:"fab fa-steam"}'
    ',{id:"bluesky",label:"Bluesky",icon:"fas fa-cloud"}'
    ',{id:"kick",label:"Kick",icon:"fas fa-video"}'
    ',{id:"hackernews",label:"Hacker News",icon:"fab fa-hacker-news"}'
    ',{id:"stackexchange",label:"Stack Exchange",icon:"fab fa-stack-exchange"}'
    ',{id:"wayback",label:"Wayback Machine",icon:"fas fa-history"}'
    ',{id:"pgp",label:"PGP keys",icon:"fas fa-key"}'
    ',{id:"ahmia",label:"Ahmia (.onion)",icon:"fas fa-mask"}'
    ',{id:"darkweb",label:"Dark web",icon:"fas fa-spider"}'
    ',{id:"phone",label:"Phone (+number)",icon:"fas fa-phone"}'
    ',{id:"crypto",label:"Crypto wallet",icon:"fas fa-wallet"}'
)
_EMAIL_IDS = '"userscanner","emailreg","gravatar","pgp","ahmia","darkweb"'
_USER_IDS = (
    '"maigret","whatsmyname","userscanner","darksherlock","telegram","snapchat",'
    '"steam","bluesky","kick","hackernews","stackexchange","wayback","pgp","ahmia",'
    '"darkweb","phone","crypto"'
)
_HOOK = "window.__osinttoys&&window.__osinttoys.extend(this,e,{gate},{fresh})"

SIDEBAR = (
    '{title:"Dashboard",icon:"fa-gauge-high",link:"/principal",home:!0},'
    '{title:"Investigation",icon:"fa-magnifying-glass",link:"/gatherer"},'
    '{title:"Identity",icon:"fa-id-card",link:"/profile"},'
    '{title:"Graph",icon:"fa-circle-nodes",link:"/graph"},'
    '{title:"Timeline",icon:"fa-timeline",link:"/timeline"},'
    '{title:"API keys",icon:"fa-key",link:"/apikeys"},'
    '{title:"About",icon:"fa-circle-info",link:"/about"}]'
)
QUICK_PLACEHOLDER = '"placeholder","E-mail, username, phone, domain, IP or wallet"'
QUICK_HINT = 'k(7,"Press Enter to search \\xB7 separate several with commas")'
FOOTER = '"Powered by"'  # the OSINT Community logo follows it (osinttoys.css)

# (description, old, new) — applied to whichever bundle file contains `old`.
JS_PATCHES = [
    ("footer", '"I Know You"', FOOTER),
    (
        "sidebar: names + icons",
        '{title:"Principal",icon:"fa-house",link:"/principal",home:!0},{title:"Gatherer",icon:"fa-binoculars",link:"/gatherer"},{title:"Profile",icon:"fa-user",link:"/profile"},{title:"Timeline",icon:"fa-stopwatch",link:"/timeline"},{title:"ApiKeys",icon:"fa-key",link:"/apikeys"}]',
        SIDEBAR,
    ),
    (
        "layout: search service for the dashboard",
        "constructor(){this.searchService.onSubmit(t=>{",
        "constructor(){window.__otSearch=this.searchService;this.searchService.onSubmit(t=>{",
    ),
    ("quick search placeholder", '"placeholder","Enter an email"', QUICK_PLACEHOLDER),
    (
        "advanced search username placeholder",
        '"placeholder","Username"',
        '"placeholder","Username, +phone or wallet"',
    ),
    (
        "advanced search username label",
        'k(28,"USERNAME")',
        'k(28,"USERNAME \\xB7 PHONE \\xB7 WALLET")',
    ),
    (
        "quick search -> auto-detect",
        "this.gathererStore.gatherByEmail(t)",
        'this.gathererStore.gatherAdvance(window.__osinttoys?window.__osinttoys.form(t):{email:t,username:t.split("@")[0]})',
    ),
    (
        "search service form builder",
        'function p(s){return{email:s,username:s.split("@")[0]??""',
        'function p(s){if(window.__osinttoys)return window.__osinttoys.form(s);return{email:s,username:s.split("@")[0]??""',
    ),
    (
        "gatherAdvance -> identity modules",
        '"search",o,"iKy",1)}}gatherAdvanceIncremental(',
        '"search",o,"iKy",1)}'
        + _HOOK.format(gate="s", fresh=1)
        + "}gatherAdvanceIncremental(",
    ),
    (
        "gatherAdvanceIncremental -> identity modules",
        '"search",r,"iKy",1)}}executeIfAllowed(',
        '"search",r,"iKy",1)}' + _HOOK.format(gate="i", fresh=0) + "}executeIfAllowed(",
    ),
    (
        "e-mail module toggles",
        '{id:"hudsonrock",label:"Hudson Rock",icon:"fas fa-bug"}]',
        '{id:"hudsonrock",label:"Hudson Rock",icon:"fas fa-bug"}' + EMAIL_TOGGLES + "]",
    ),
    (
        "username module toggles",
        '{id:"search",label:"Search",icon:"fas fa-search"}]',
        '{id:"search",label:"Search",icon:"fas fa-search"}' + USERNAME_TOGGLES + "]",
    ),
    (
        "re-search: changed e-mail modules",
        'let c=["emailrep","leaklookup","holehe","peopledatalabs","leaks","socialscan","hudsonrock"];',
        'let c=["emailrep","leaklookup","holehe","peopledatalabs","leaks","socialscan","hudsonrock",'
        + _EMAIL_IDS
        + "];",
    ),
    (
        "re-search: changed username modules",
        'let p=["dorks","search","hudsonrock"];',
        'let p=["dorks","search","hudsonrock",' + _USER_IDS + "];",
    ),
    ("quick search hint", 'k(7,"Hit enter to search")', QUICK_HINT),
    (
        "empty page hint",
        "To collect information it is necessary to enter an e-mail address in the search window that can be activated from the magnifying glass present in the button above, below or from the magnifying glass located in the upper right corner.",
        "Start a search from the dashboard, the buttons here or the search box at the top right (press /). An e-mail, a username, a phone number, a domain, an IP address or a wallet: several at once, separated by commas.",
    ),
    # the word clouds of the Identity page overlap and drop what does not fit;
    # osinttoys.js lists the same values instead
    (
        "identity page values",
        "toLabelCloud(h){return h.map(",
        "toLabelCloud(h){window.__otProfile=this.store;return h.map(",
    ),
    ("logo alt text", '"iKy Logo"', '"OSINTToys"'),
    # /result long-polls for OSINTTOYS_RESULT_WAIT (5s) then the UI polls /state
    # every 2s; upstream gives up after 60 polls (2 min) — too short for
    # maigret / user-scanner sweeps queued behind a big scan. 10 minutes.
    (
        "state polling: 2 min -> 10 min",
        "pollTaskUntilDone(e,t,s,a){if(a>=60){",
        "pollTaskUntilDone(e,t,s,a){if(a>=300){",
    ),
    # Upstream fires the gather (dozens of requests + toasts) and only then
    # navigates; the first lazy load of the Gatherer page can stall behind
    # that burst and the UI stays on Home. Navigate first, then gather.
    (
        "quick search -> /gatherer",
        'for(let i of this.listeners)i(e);this.router.navigate(["/gatherer"])}',
        'this.router.navigate(["/gatherer"]).finally(()=>{for(let i of this.listeners)i(e)})}',
    ),
    (
        "advanced search -> /gatherer",
        'for(let e of this.advListeners)e(t);this.router.navigate(["/gatherer"])',
        'this.router.navigate(["/gatherer"]).finally(()=>{for(let e of this.advListeners)e(t)})',
    ),
]


OWN = ("osinttoys.js", "osinttoys.css", "graph.js")

SPLASH = (
    '<div id="ot-splash" role="presentation">'
    '<div class="ot-splash-in">'
    '<img class="ot-splash-logo" src="assets/images/logo.png" alt="OSINTToys">'
    '<p class="ot-splash-tag">#OSINTforGood</p>'
    '<div class="ot-splash-bar"><i></i></div>'
    '<div class="ot-splash-by"><span>Powered by</span>'
    '<img src="assets/images/osint-community.png" alt="OSINT Community"></div>'
    "</div></div>"
)


def _bundle_files(root: Path) -> list[Path]:
    files = [*root.glob("*.js"), *root.glob("*.css"), root / "index.html"]
    return sorted(p for p in files if p.name not in OWN)


def _assets(root: Path) -> None:
    a = HERE / "assets"
    images = root / "assets" / "images"
    images.mkdir(parents=True, exist_ok=True)
    shutil.copy(a / "osinttoys-logo-light.png", images / "logo.png")
    shutil.copy(a / "osinttoys-mark-light.png", images / "osinttoys-mark-light.png")
    shutil.copy(a / "osint-community.png", images / "osint-community.png")
    # the upstream logo and the old atmospheric background are not used
    for gone in (images / "iKy-Logo.png", images / "blur-bg.jpg"):
        gone.unlink(missing_ok=True)
    shutil.copy(a / "favicon.png", root / "favicon.png")
    shutil.copy(a / "favicon.png", root / "favicon-32x32.png")
    shutil.copy(a / "favicon.png", root / "osinttoys-icon.png")
    shutil.copy(a / "favicon.ico", root / "favicon.ico")
    shutil.copy(a / "apple-touch-icon.png", root / "apple-touch-icon.png")
    # self-hosted fonts (SIL OFL): Archivo + IBM Plex Mono
    shutil.copytree(
        a / "font" / "osinttoys",
        root / "assets" / "font" / "osinttoys",
        dirs_exist_ok=True,
    )
    # relationship graph: Cytoscape.js + fCoSE (MIT), loaded on /graph only
    shutil.copytree(a / "graph", root / "assets" / "graph", dirs_exist_ok=True)
    for name in OWN:
        shutil.copy(HERE / name, root / name)


def _index(html: str) -> str:
    html = re.sub(
        r"<title>.*?</title>",
        "<title>OSINTToys \u00b7 #OSINTforGood</title>",
        html,
        count=1,
        flags=re.S,
    )
    # fonts from Google (osinttoys.css self-hosts them)
    html = re.sub(
        r'\s*<link rel="preconnect" href="https://fonts\.g[^"]*"[^>]*>', "", html
    )
    html = re.sub(
        r"<style>(?:@font-face\{[^}]*fonts\.gstatic\.com[^}]*\})+</style>", "", html
    )
    if "osinttoys.js" not in html:
        html = html.replace(
            "</head>", '  <script src="osinttoys.js"></script>\n</head>', 1
        )
    if "osinttoys.css" not in html:
        html = html.replace(
            "</head>", '  <link rel="stylesheet" href="osinttoys.css">\n</head>', 1
        )
    html = re.sub(
        r'(name="theme-color" content=")#[0-9a-fA-F]{6}', r"\g<1>#" + INK, html
    )
    # versioned icon links: browsers keep a cached favicon for a long time
    html = re.sub(
        r'\s*<link rel="(?:icon|shortcut icon|apple-touch-icon)"[^>]*>', "", html
    )
    html = html.replace(
        "</head>",
        '  <link rel="icon" type="image/png" sizes="256x256" href="osinttoys-icon.png?v=4">\n'
        '  <link rel="icon" type="image/x-icon" href="favicon.ico?v=4">\n'
        '  <link rel="apple-touch-icon" href="apple-touch-icon.png?v=4">\n</head>',
        1,
    )
    if 'id="ot-splash"' not in html:
        html = re.sub(
            r"(<body[^>]*>)", lambda m: m.group(1) + "\n  " + SPLASH, html, count=1
        )
    return html


def patch(root: Path) -> list[str]:
    root = Path(root)
    report: list[str] = []
    if not (root / "index.html").is_file():
        raise SystemExit(f"{root} does not look like a built frontend (no index.html)")
    # Idempotent: every step checks whether it is already applied, so a
    # patched tree can be re-run to pick up newly added patches.

    # 1. assets
    _assets(root)
    report.append("assets: logo, favicon, fonts, osinttoys.css, osinttoys.js, graph")

    # 2. colours + anchored patches
    pending = list(JS_PATCHES)
    texts: list[str] = []
    for path in _bundle_files(root):
        text = path.read_text(encoding="utf-8")
        original = text
        for rx, new in COLOR_MAP:
            text = rx.sub(new, text)
        for item in list(pending):
            desc, old, new = item
            count = text.count(old)
            if new in text or rebrand(new) in text:
                pending.remove(item)
                report.append(f"done {desc} ({path.name})")
            elif count == 1:
                text = text.replace(old, new)
                pending.remove(item)
                report.append(f"ok   {desc} ({path.name})")
            elif count > 1:
                pending.remove(item)
                report.append(f"SKIP {desc}: ambiguous anchor in {path.name}")
        text = rebrand(text)
        texts.append(text)
        if text != original:
            path.write_text(text, encoding="utf-8")
    for desc, _, new in pending:
        # an alternative anchor put it in place
        if any(new in t or rebrand(new) in t for t in texts):
            report.append(f"done {desc}")
        else:
            report.append(f"SKIP {desc}: anchor not found (different upstream build?)")

    # 3. index.html: title, stylesheet + helper script (before the bundle), splash
    index = root / "index.html"
    html = index.read_text(encoding="utf-8")
    fixed = _index(html)
    if fixed != html:
        index.write_text(fixed, encoding="utf-8")
    report.append("index.html: title, osinttoys.css, osinttoys.js, splash")

    (root / MARKER).write_text("\n".join(report) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    for line in patch(Path(sys.argv[1])):
        print(line)
