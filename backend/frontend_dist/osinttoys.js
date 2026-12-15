/* OSINTToys — runtime helper for the web UI.  #OSINTforGood
 *
 * Loaded before the Angular bundle (see tools/ui_build/patch.py). The
 * bundle is patched in a few tiny places to call into this object:
 *   - quick search  -> window.__osinttoys.form(term)   (auto-detects the selector)
 *   - gatherAdvance / gatherAdvanceIncremental -> window.__osinttoys.extend(...)
 *     which fires the identity modules the stock UI does not know about.
 *   - the layout hands its search service to window.__otSearch, so the
 *     dashboard can start a search without going through the overlay.
 *
 * It also renders "More sources": the stock Gatherer page only has cards
 * for its own modules, so results of the extended modules (maigret,
 * dark-sherlock, phone, crypto, ...) are captured from /result responses
 * and drawn as OSINTToys cards under the stock ones.
 *
 * Every captured result is also kept in a small store (window.__osinttoys.
 * state()) that the relationship graph (graph.js, /graph) and the home
 * dashboard are built from.
 */
(function () {
  "use strict";

  var root = document.documentElement;
  // theme scope for osinttoys.css (outranks the Angular component styles)
  root.classList.add("ot");

  // Splash (markup is static in index.html so it paints before any script):
  // once per tab session, skippable with a click or any key.
  var SPLASH_KEY = "osinttoys:splash";
  var splashSeen = false;
  try { splashSeen = sessionStorage.getItem(SPLASH_KEY) === "1"; } catch (e) { /* no storage */ }
  if (splashSeen) root.classList.add("ot-nosplash");

  function endSplash() {
    if (root.classList.contains("ot-nosplash") || root.classList.contains("ot-splash-out")) return;
    try { sessionStorage.setItem(SPLASH_KEY, "1"); } catch (e) { /* no storage */ }
    root.classList.add("ot-splash-out");
    setTimeout(function () {
      root.classList.add("ot-nosplash");
      var el = document.getElementById("ot-splash");
      if (el) el.remove();
    }, 450);
  }
  function startSplash() {
    var el = document.getElementById("ot-splash");
    if (!el || splashSeen) { if (el) el.remove(); return; }
    var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    setTimeout(endSplash, calm ? 900 : 2400);
    el.addEventListener("click", endSplash);
    document.addEventListener("keydown", endSplash, { once: true });
  }

  var EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/;
  var PHONE = /^\+?[\d\s().\-]{7,20}$/;
  var WALLET = /^(0x[a-fA-F0-9]{40}|(bc1|ltc1)[a-z0-9]{20,90}|T[1-9A-HJ-NP-Za-km-z]{33}|[13LMD][1-9A-HJ-NP-Za-km-z]{25,34}|[48][1-9A-HJ-NP-Za-km-z]{94})$/;

  // Real endings only: "acme.com" is a domain, "john.doe" a handle. Same list
  // as backend/factories/netkit.py (two letters = country code).
  var TLDS = {};
  (
    "academy accountant aero agency amazon amsterdam app apple arpa art asia attorney auto band bank bar " +
    "beauty beer berlin best bike bio biz blog build builders buzz cafe capital car care careers cars " +
    "cash cat center chat church city click clinic cloud club codes coffee college com community company " +
    "computer computers construction consulting cool coop courses credit cyou deals dental design dev " +
    "diamonds digital directory discount doctor domains earth edu email energy engineering enterprises " +
    "equipment estate exchange expert fashion film finance financial fitness flights foo food football " +
    "foundation fun fund game games gift gifts global gmbh gold golf google gov green group guru health " +
    "healthcare help holdings holiday homes hospital host hosting hotel hotels house icu inc industries " +
    "info institute insurance int international investments ist istanbul jewelry jobs kitchen land law " +
    "lawyer legal life limited link live llc llp loan loans lol london ltd luxury management market " +
    "marketing markets media microsoft mil mobi money monster moscow mov museum music name net network " +
    "news ngo ninja nyc one ong onion online org organic page paris partners parts pharmacy photo " +
    "photography photos pizza play post press pro properties pub recipes repair report restaurant review " +
    "reviews rocks run sale school science security services shop site social software solar solutions " +
    "space sport store studio style supply support systems tax taxi team tech technology tel today tokyo " +
    "tools top tours trading training travel university vacations vegas ventures video vip website wiki " +
    "win wine work works world xyz yoga zip zone "
  ).trim().split(" ").forEach(function (t) { TLDS[t] = 1; });
  var DOMAIN = /^(?=.{4,253}$)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)+([a-z]{2,24}|xn--[a-z0-9-]{2,59})$/;
  var IPV4 = /^(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)$/;

  function isIp(v) {
    if (IPV4.test(v)) return true;
    if (!/^[0-9a-f:.]+$/i.test(v) || v.split(":").length < 3) return false;
    try { return !!new URL("http://[" + v + "]/"); } catch (e) { return false; }
  }
  // "https://Acme.com/" -> "acme.com"; a link to a page is left alone
  function hostOf(v) {
    var m = /^https?:\/\/([^\/?#:]+)(?::\d+)?\/?$/i.exec(v);
    return m ? m[1].toLowerCase() : v;
  }
  function isDomain(v) {
    var m = DOMAIN.exec(hostOf(v).toLowerCase());
    return !!m && (m[1].length === 2 || m[1].indexOf("xn--") === 0 || TLDS[m[1]] === 1);
  }

  // Identity modules for a username / handle (same set as backend chain.py)
  var USERNAME_MODULES = [
    "maigret", "userscanner", "darksherlock", "whatsmyname", "telegram",
    "steam", "bluesky", "hackernews", "stackexchange", "kick", "snapchat",
    "instagram", "wayback", "pgp", "ahmia", "darkweb",
  ];
  var DOMAIN_MODULES = ["domaininfo", "crosslinked", "wayback", "pgp", "ahmia", "darkweb"];
  var EMAIL_MODULES = ["userscanner", "emailreg", "gravatar", "pgp", "ahmia", "darkweb"];

  function kind(value) {
    var v = String(value || "").trim();
    if (!v) return "empty";
    if (v.charAt(0) === "@") return "username"; // "@john.me" is a handle
    if (EMAIL.test(v)) return "email";
    if (isIp(v)) return "ip"; // before phones: both are digits and dots
    if (WALLET.test(v)) return "wallet";
    var digits = v.replace(/[\s().\-]/g, "");
    if ((v.charAt(0) === "+" && PHONE.test(v) && digits.length >= 9) || /^0?\d{10,14}$/.test(digits)) return "phone";
    if (isDomain(v)) return "domain";
    return "username";
  }

  function emptyForm() {
    return {
      email: "", username: "", twitter: "", instagram: "", linkedin: "",
      github: "", tiktok: "", tinder: "", venmo: "", reddit: "", spotify: "",
      twitch: "", keybase: "", mastodon: "", youtube: "",
    };
  }

  // Quick search. Several selectors can be given at once, separated by
  // commas, semicolons or new lines ("john@acme.com, johndoe, +90532...").
  // The first e-mail fills the e-mail field, the first other selector the
  // username field; the rest run through extend() as extra roots.
  var extras = [];
  var roots = [];          // selectors the analyst typed for the current case
  var results = {};        // "module|param" -> raw result (every module)
  var listeners = [];
  var storeRef = null;     // the Angular gatherer store (set by extend)

  // The case survives a page reload (this tab only). Storage can be
  // unavailable or full: the graph then just starts empty after a reload.
  var CASE_KEY = "osinttoys:case";
  var saveTimer = 0;
  try {
    var saved = JSON.parse(sessionStorage.getItem(CASE_KEY) || "null");
    if (saved && saved.results && typeof saved.results === "object") {
      results = saved.results;
      roots = Array.isArray(saved.roots) ? saved.roots : [];
    }
  } catch (e) { /* no storage */ }

  function save() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(function () {
      try { sessionStorage.setItem(CASE_KEY, JSON.stringify({ roots: roots, results: results })); }
      catch (e) { try { sessionStorage.removeItem(CASE_KEY); } catch (e2) { /* no storage */ } }
    }, 800);
  }

  function notify() {
    save();
    listeners.forEach(function (fn) { try { fn(); } catch (e) { /* listener error */ } });
  }

  function splitTerms(term) {
    return String(term || "")
      .split(/[,;\n]+/)
      .map(function (t) {
        t = t.trim();
        // the @ stays only where it tells a handle from a domain (@john.me)
        if (/^@[^@]+$/.test(t) && !isDomain(t.slice(1))) t = t.slice(1);
        return isDomain(t) ? hostOf(t).toLowerCase() : t;
      })
      .filter(Boolean);
  }

  // Recent investigations (this browser only, cleared from the dashboard).
  var RECENT_KEY = "osinttoys:recent";
  function recent() {
    try {
      var list = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
      return Array.isArray(list) ? list.filter(function (r) { return r && r.q; }) : [];
    } catch (e) { return []; }
  }
  function remember(q) {
    q = String(q || "").trim();
    if (!q) return;
    var list = recent().filter(function (r) { return r.q.toLowerCase() !== q.toLowerCase(); });
    list.unshift({ q: q, t: Date.now() });
    try { localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, 8))); } catch (e) { /* no storage */ }
  }
  function forget() {
    try { localStorage.removeItem(RECENT_KEY); } catch (e) { /* no storage */ }
  }

  function form(term) {
    var f = emptyForm();
    extras = [];
    splitTerms(term).forEach(function (t) {
      var k = kind(t);
      // domains and addresses have modules of their own: the stock username
      // sweep must not see them
      if (k === "domain" || k === "ip" || t.charAt(0) === "@") extras.push(t);
      else if (k === "email" && !f.email) f.email = t;
      else if (k !== "email" && !f.username) f.username = t;
      else extras.push(t);
    });
    return f;
  }

  function runFor(run, value) {
    var k = kind(value);
    if (k === "phone") run("phone", value, "User", 100);
    else if (k === "wallet") run("crypto", value, "User", 100);
    else if (k === "ip") run("ipinfo", value, "User", 100);
    else if (k === "domain") DOMAIN_MODULES.forEach(function (m) { run(m, value, "User", 100); });
    else if (k === "email") ["holehe", "emailrep"].concat(EMAIL_MODULES).forEach(function (m) { run(m, value, "User", 100); });
    else ["github", "search"].concat(USERNAME_MODULES).forEach(function (m) { run(m, value.replace(/^@/, ""), "User", 100); });
  }

  function extend(store, e, gate, fresh) {
    storeRef = store;
    if (fresh) {
      resetFeed();
      results = {};
      sideSeen = {};
      sideQueue = [];
      generation++;
      roots = [e && e.email, e && e.username].concat(extras).filter(Boolean).map(String);
      roots = roots.filter(function (r, i) {
        return roots.findIndex(function (x) { return same(x, r); }) === i;
      });
      remember(roots.join(", "));
      notify();
    }
    try {
      var run = function (module, param, from, score) {
        if (param && (!gate || gate(module))) store.executeIfAllowed(module, param, from, score);
      };
      if (e && e.username) {
        var u = String(e.username).trim();
        var k = kind(u);
        if (k === "phone") run("phone", u, "User", 100);
        else if (k === "wallet" || k === "ip" || k === "domain") runFor(run, k === "domain" ? hostOf(u).toLowerCase() : u);
        else if (k === "email") EMAIL_MODULES.forEach(function (m) { run(m, u, "User", 100); });
        else ["github"].concat(USERNAME_MODULES).forEach(function (m) { run(m, u.replace(/^@/, ""), "User", 100); });
      }
      if (e && e.email) {
        EMAIL_MODULES.forEach(function (m) { run(m, e.email, "User", 100); });
        if (!e.username) {
          var local = String(e.email).split("@")[0];
          USERNAME_MODULES.forEach(function (m) { run(m, local, "auto", 1); });
        }
      }
      if (fresh && extras.length) {
        var more = extras;
        extras = [];
        more.forEach(function (v) { runFor(run, v); });
      }
    } catch (err) {
      if (window.console) console.warn("osinttoys: extend failed", err);
    }
  }


  // ------------------------------------------------------------------
  // More sources (results of the extended modules)
  // ------------------------------------------------------------------
  var NATIVE = {
    emailrep: 1, leaklookup: 1, holehe: 1, peopledatalabs: 1, leaks: 1,
    socialscan: 1, hudsonrock: 1, dorks: 1, search: 1, github: 1, keybase: 1,
    linkedin: 1, mastodon: 1, reddit: 1, spotify: 1, tiktok: 1, twitch: 1,
    twitter: 1, venmo: 1, youtube: 1, tweetiment: 1, twitter_info: 1,
    twitter_infos: 1, twitter_comp: 1, twitter_comps: 1, instagram: 1, tinder: 1,
  };
  var LABEL = {
    maigret: "Maigret", userscanner: "User-Scanner", darksherlock: "Dark-Sherlock",
    whatsmyname: "WhatsMyName", telegram: "Telegram", steam: "Steam",
    bluesky: "Bluesky", hackernews: "Hacker News", stackexchange: "Stack Exchange",
    kick: "Kick", snapchat: "Snapchat", wayback: "Wayback Machine", pgp: "PGP keys",
    ahmia: "Ahmia (.onion)", darkweb: "Dark web", gravatar: "Gravatar", emailreg: "E-mail registrations", domaininfo: "Domain", ipinfo: "IP address",
    phone: "Phone", crypto: "Crypto wallet", crossref: "Cross-analysis",
    gitsniff: "GitSniff", crosslinked: "CrossLinked", gitlab: "GitLab",
    // stock modules (names used by the graph)
    github: "GitHub", twitter: "Twitter / X", instagram: "Instagram", reddit: "Reddit",
    linkedin: "LinkedIn", tiktok: "TikTok", keybase: "Keybase", mastodon: "Mastodon",
    spotify: "Spotify", twitch: "Twitch", youtube: "YouTube", venmo: "Venmo",
    holehe: "Holehe", emailrep: "EmailRep", leaklookup: "Leak-Lookup", peopledatalabs: "People Data Labs",
    leaks: "Leaks", socialscan: "SocialScan", hudsonrock: "Hudson Rock", dorks: "Dorks", search: "Web search",
  };
  var ICON = {
    maigret: "fas fa-user-astronaut", userscanner: "fas fa-user-check",
    darksherlock: "fas fa-user-secret", whatsmyname: "fas fa-id-badge",
    telegram: "fab fa-telegram", steam: "fab fa-steam", bluesky: "fas fa-cloud",
    hackernews: "fab fa-hacker-news", stackexchange: "fab fa-stack-exchange",
    kick: "fas fa-video", snapchat: "fab fa-snapchat", wayback: "fas fa-clock-rotate-left",
    pgp: "fas fa-key", ahmia: "fas fa-mask", darkweb: "fas fa-spider",
    gravatar: "fas fa-circle-user", emailreg: "fas fa-envelope-open-text", domaininfo: "fas fa-globe", ipinfo: "fas fa-server", phone: "fas fa-phone", crypto: "fas fa-wallet",
    crossref: "fas fa-diagram-project", gitsniff: "fab fa-git-alt",
    crosslinked: "fab fa-linkedin", gitlab: "fab fa-gitlab",
  };
  var MAX_ROWS = 40;
  var CAT_LABEL = {
    underground: "Underground forum", forum: "Forum", social: "Social network",
    messaging: "Messaging", dev: "Developer", coding: "Developer", gaming: "Gaming",
    video: "Video", music: "Music", art: "Art and design", photo: "Photo",
    dating: "Dating", finance: "Finance", crypto: "Crypto", shopping: "Shopping",
    blog: "Blog", identity: "Keys and identity", professional: "Professional",
  };

  var NETWORK = /HTTP 0|ConnectionPool|Max retries|ProxyError|timed? ?out|network|erisilemedi|not reachable|blocked/i;

  // Backend reasons can be raw exception text; keep the useful part.
  function cleanReason(r) {
    r = String(r || "").replace(/^warn: /, "").trim();
    if (!r) return "The source returned an error.";
    if (NETWORK.test(r)) {
      var host = (r.match(/https?:\/\/([^/\s'"]+)/) || r.match(/host='([^']+)'/) || [])[1];
      return "Could not reach " + (host || "the source") + ". Check the network or proxy and run the search again.";
    }
    return r.length > 160 ? r.slice(0, 157) + "..." : r;
  }
  var feed = {};          // "module|param" -> parsed result
  var edges = [];         // pivot trail: {from, module, to, via}
  var ran = {};           // selector -> modules that answered for it
  var order = [];

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function safeUrl(u) {
    u = String(u || "");
    return /^https?:\/\//i.test(u) ? u : "";
  }
  function pick(result, key) {
    for (var i = 0; i < result.length; i++) {
      var el = result[i];
      if (el && typeof el === "object" && key in el) return el[key];
    }
    return undefined;
  }

  // force: a stock module run here for a second value (the stock card only
  // shows the first one), so it gets a feed card too
  function parse(result, force) {
    if (!Array.isArray(result)) return null;
    var module = pick(result, "module");
    if (!module || (NATIVE[module] && !force)) return null;
    var raw = pick(result, "raw");
    var head = Array.isArray(raw) && raw[0] && raw[0].status ? raw[0] : null;
    var graphic = pick(result, "graphic") || [];
    var nodes = [];
    for (var g = 0; g < graphic.length; g++) {
      if (graphic[g] && Array.isArray(graphic[g][module])) { nodes = graphic[g][module]; break; }
    }
    var cats = {};
    var profile = pick(result, "profile") || [];
    profile.forEach(function (p) {
      (p && p.social || []).forEach(function (s) {
        if (s && s.url) cats[s.url] = s.category || "";
        if (s && s.name) cats["name:" + String(s.name).toLowerCase()] = s.category || "";
      });
    });
    var extra = {};
    for (var gi = 0; gi < graphic.length; gi++) {
      var gk = graphic[gi] && Object.keys(graphic[gi])[0];
      if (gk === "activity" || gk === "places") extra[gk] = graphic[gi][gk];
    }
    return {
      activity: extra.activity || null,
      module: module,
      param: pick(result, "param") || "",
      validation: pick(result, "validation") || "",
      status: head ? String(head.status).toLowerCase() : "ok",
      reason: head ? (head.reason || "") : "",
      root: nodes[0] || null,
      rows: nodes.slice(1),
      cats: cats,
    };
  }

  function catOf(item, row) {
    var c = item.cats[row.help] || item.cats["name:" + String(row.title || "").toLowerCase()] || "";
    return String(c).split(",")[0].trim().toLowerCase();
  }

  // 24 bars of activity by UTC hour, with the local-time estimate.
  function activityHtml(a) {
    if (!a || !a.samples) return "";
    var max = Math.max.apply(null, a.hours_utc) || 1;
    var bars = a.hours_utc.map(function (n, h) {
      var hgt = Math.max(2, Math.round((n / max) * 40));
      return '<rect x="' + (h * 11) + '" y="' + (44 - hgt) + '" width="8" height="' + hgt + '" rx="1"><title>' +
        (h < 10 ? "0" : "") + h + ":00 UTC — " + n + "</title></rect>";
    }).join("");
    return '<div class="ot-act"><svg viewBox="0 0 264 58" role="img" aria-label="Activity by hour (UTC)">' + bars +
      '<text x="0" y="56">00</text><text x="121" y="56">12</text><text x="264" y="56" text-anchor="end">23 UTC</text></svg>' +
      '<p>' + (a.estimate ? "Likely time zone <b>" + esc(a.estimate) + "</b> — " : "") + esc(a.basis) + "</p></div>";
  }

  function cardHtml(item) {
    var label = LABEL[item.module] || item.module;
    var sub = item.root && item.root.subtitle ? item.root.subtitle : (item.rows.length + (item.rows.length === 1 ? " result" : " results"));
    var icon = ICON[item.module] || (item.root && item.root.icon) || "fas fa-eye";
    var h = '<article class="ot-card ot-' + esc(item.status) + '">' +
      '<header class="ot-card-h"><i class="' + esc(icon) + '"></i>' +
      '<span class="ot-card-t">' + esc(label) + '</span>' +
      '<span class="ot-card-p">' + esc(item.param) + '</span>' +
      '<span class="ot-card-n">' + esc(sub) + '</span>' +
      '<span class="ot-val ot-val-' + esc(item.validation) + '" title="validation: ' + esc(item.validation) + '"></span></header>';
    h += activityHtml(item.activity);
    if (item.status !== "ok") {
      h += '<div class="ot-card-msg">' + esc(cleanReason(item.reason)) + "</div>";
    } else if (!item.rows.length) {
      h += '<div class="ot-card-msg">Nothing found for this selector.</div>';
    } else {
      h += '<ul class="ot-rows">';
      item.rows.slice(0, MAX_ROWS).forEach(function (r) {
        if (r.handles && r.handles.length) { h += handlesRow(r); return; }
        if (r.picture) { h += reverseRow(r); return; }
        var url = safeUrl(r.help);
        var cat = catOf(item, r);
        var title = esc(r.title || r["name-node"] || "");
        h += "<li>" +
          '<i class="' + esc(r.icon || "fas fa-angle-right") + '"></i>' +
          '<span class="ot-r-t">' + (url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + title + "</a>" : title) + "</span>" +
          (function () {
            // with a category label the subtitle is usually the same tag;
            // show where the account lives instead
            var plain = String(r.subtitle || "").toLowerCase();
            var isTag = !plain || plain === cat || plain.split(",")[0].trim() === cat;
            var sub = cat && url && isTag ? url.replace(/^https?:\/\/(www\.)?/i, "").replace(/\/$/, "") : r.subtitle;
            return sub ? '<span class="ot-r-s">' + esc(sub) + "</span>" : "";
          })() +
          (cat ? '<span class="ot-cat ot-cat-' + esc(cat.replace(/[^a-z]/g, "")) + '">' + esc(CAT_LABEL[cat] || (cat.charAt(0).toUpperCase() + cat.slice(1))) + "</span>" : "") +
          (!url && r.help ? '<span class="ot-r-h">' + esc(r.help) + "</span>" : "") +
          "</li>";
      });
      if (item.rows.length > MAX_ROWS) h += '<li class="ot-more">' + (item.rows.length - MAX_ROWS) + " more on the Identity page</li>";
      h += "</ul>";
    }
    return h + "</article>";
  }

  // "Handle patterns to try": each one starts a search when clicked.
  function handlesRow(r) {
    return '<li class="ot-row-wide"><i class="' + esc(r.icon || "fas fa-user-tag") + '"></i>' +
      '<span class="ot-r-t">' + esc(r.title) + '</span><span class="ot-r-s ot-chips">' +
      r.handles.map(function (hd) {
        return '<button type="button" class="ot-chip" data-ot-search="' + esc(hd) + '" title="Search ' + esc(hd) + '">' + esc(hd) + "</button>";
      }).join("") + "</span></li>";
  }

  // Reverse image search on three engines for one picture.
  function reverseRow(r) {
    var links = reverseLinks(r.picture);
    return '<li class="ot-row-wide"><i class="fas fa-magnifying-glass"></i>' +
      '<span class="ot-r-t">' + esc(r.title) + '</span><span class="ot-r-s ot-chips">' +
      '<img class="ot-thumb" src="' + esc(safeUrl(r.picture)) + '" alt="" loading="lazy" referrerpolicy="no-referrer">' +
      Object.keys(links).map(function (k) {
        return '<a class="ot-chip" href="' + esc(links[k]) + '" target="_blank" rel="noopener noreferrer">' + esc(k) + "</a>";
      }).join("") + (r.subtitle ? '<span class="ot-chip-note">' + esc(r.subtitle) + "</span>" : "") + "</span></li>";
  }

  function reverseLinks(picture) {
    var u = encodeURIComponent(String(picture || ""));
    return {
      Yandex: "https://yandex.com/images/search?rpt=imageview&url=" + u,
      Bing: "https://www.bing.com/images/search?view=detailv2&iss=sbi&q=imgurl:" + u,
      "Google Lens": "https://lens.google.com/uploadbyurl?url=" + u,
    };
  }

  // Start a new search from the UI (same path as typing it in the search box).
  function search(value) {
    var svc = window.__otSearch;
    if (svc && typeof svc.submit === "function") {
      if (value && String(value).trim()) svc.submit(String(value));
      else svc.open();
      return;
    }
    var btn = document.querySelector(".header-search-btn");
    if (!btn) return;
    btn.click();
    setTimeout(function () {
      var input = document.querySelector("ott-search-overlay input");
      if (!input) return;
      input.focus();
      if (!value) return; // just open the search box
      input.value = String(value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true }));
    }, 350);
  }

  document.addEventListener("click", function (ev) {
    var t = ev.target && ev.target.closest && ev.target.closest("[data-ot-search]");
    if (t) { ev.preventDefault(); search(t.getAttribute("data-ot-search")); }
  });

  // findings first, then empty, then failed modules
  function ranked() {
    function rank(it) { return it.status !== "ok" ? 2 : (it.rows.length ? 0 : 1); }
    return order.slice().sort(function (a, b) { return rank(feed[a]) - rank(feed[b]); });
  }

  var renderQueued = false;
  function render() {
    renderQueued = false;
    var shell = document.querySelector(".gatherer-page");
    if (!shell) return;
    var box = document.getElementById("ot-feed");
    if (!box) {
      box = document.createElement("section");
      box.id = "ot-feed";
      shell.appendChild(box);
    }
    shell.classList.toggle("ot-has-feed", order.length > 0);
    if (!order.length && !edges.length) { box.innerHTML = ""; box.hidden = true; return; }
    box.hidden = false;
    // Cards only for modules that found something; the rest collapse into
    // two short lines so the page is not a wall of empty boxes.
    var found = 0, cards = [], empty = [], down = [];
    ranked().forEach(function (k) {
      var it = feed[k];
      var label = LABEL[it.module] || it.module;
      if (it.status === "ok" && it.rows.length) { found += it.rows.length; cards.push(cardHtml(it)); }
      else if (it.status === "fail" || NETWORK.test(it.reason || "")) down.push('<span title="' + esc(cleanReason(it.reason)) + '">' + esc(label) + "</span>");
      else empty.push(esc(label));
    });
    var html =
      '<div class="ot-feed-h"><h2 class="ot-feed-t">More sources</h2>' +
      '<span class="ot-feed-s">' + found + (found === 1 ? " result" : " results") + " from " + order.length + " modules</span></div>";
    if (cards.length) html += '<div class="ot-grid">' + cards.join("") + "</div>";
    if (empty.length) html += '<p class="ot-line"><span class="ot-line-k">No results</span>' + empty.join(", ") + "</p>";
    if (down.length) html += '<p class="ot-line"><span class="ot-line-k ot-bad">Could not reach</span>' + down.join(", ") +
      '<span class="ot-line-hint">Hover a name for details. Check the network or proxy, then run the search again.</span></p>';
    box.innerHTML = html + trailHtml();
  }
  function queueRender() {
    if (renderQueued) return;
    renderQueued = true;
    (window.requestAnimationFrame || setTimeout)(render);
  }
  // Stock cards stay blank when their module failed (usually a missing API
  // key): hide them. "Module Execution" still lists the reason.
  var KEY_CARDS = ["emailrep", "leaklookup"];
  function toggleBlankCard(res) {
    var module = pick(res, "module"), raw = pick(res, "raw");
    if (KEY_CARDS.indexOf(module) < 0) return;
    var head = raw && raw[0], failed = !!(head && /^(warning|fail)$/i.test(head.status || ""));
    document.documentElement.classList.toggle("ot-blank-" + module, failed);
  }

  function resetFeed() {
    KEY_CARDS.forEach(function (m) { document.documentElement.classList.remove("ot-blank-" + m); });
    feed = {}; order = []; edges = []; ran = {}; queueRender();
  }

  function recordEdges(result) {
    if (!Array.isArray(result)) return;
    var module = pick(result, "module"), param = String(pick(result, "param") || "");
    if (!module || !param) return;
    (ran[param.toLowerCase()] = ran[param.toLowerCase()] || {})[module] = 1;
    (pick(result, "tasks") || []).forEach(function (t) {
      if (!t || !t.param || String(t.param).toLowerCase() === param.toLowerCase()) return;
      var dup = edges.some(function (x) { return x.from === param && x.to === t.param && x.module === module; });
      if (!dup) edges.push({ from: param, module: module, to: String(t.param), via: t.module });
    });
  }

  // Pivot trail: which finding led to which selector, from the roots the
  // analyst typed. Each selector lists the modules that answered for it.
  function trailHtml() {
    if (!edges.length) return "";
    var targets = {};
    edges.forEach(function (e) { targets[e.to.toLowerCase()] = 1; });
    var roots = [];
    edges.forEach(function (e) {
      if (!targets[e.from.toLowerCase()] && roots.indexOf(e.from) < 0) roots.push(e.from);
    });
    var shown = {};
    function branch(sel, depth) {
      if (depth > 3 || shown[sel.toLowerCase()]) return "";
      shown[sel.toLowerCase()] = 1;
      var kids = {};
      edges.forEach(function (e) {
        if (e.from.toLowerCase() !== sel.toLowerCase()) return;
        (kids[e.to] = kids[e.to] || []).indexOf(e.module) < 0 && kids[e.to].push(e.module);
      });
      var names = Object.keys(kids);
      if (!names.length) return "";
      return "<ul>" + names.map(function (to) {
        var mods = Object.keys(ran[to.toLowerCase()] || {});
        return '<li><span class="ot-tr-sel">' + esc(to) + '</span>' +
          '<span class="ot-tr-via">found by ' + esc(kids[to].map(function (m) { return LABEL[m] || m; }).join(", ")) + "</span>" +
          (mods.length ? '<span class="ot-tr-ran">' + mods.length + (mods.length === 1 ? " source checked" : " sources checked") + "</span>" : "") +
          branch(to, depth + 1) + "</li>";
      }).join("") + "</ul>";
    }
    var body = roots.map(function (r) {
      return '<li class="ot-tr-root"><span class="ot-tr-sel">' + esc(r) + "</span>" + branch(r, 1) + "</li>";
    }).join("");
    return '<section class="ot-trail"><h3 class="ot-trail-t">Pivot trail</h3><ul>' + body + "</ul></section>";
  }

  // ------------------------------------------------------------------
  // Lead follower. The stock store runs each module for one value only
  // (a second username for maigret, a second e-mail for emailreg... is
  // refused), which would drop most pivots. Leads the store refuses are
  // run here instead, two at a time, and land in the feed and the graph.
  // ------------------------------------------------------------------
  var sideSeen = {}, sideQueue = [], sideActive = 0, generation = 0, SIDE_MAX = 2;

  function taskexec() {
    try { return (storeRef && storeRef.gathered && storeRef.gathered().taskexec) || []; } catch (e) { return []; }
  }
  function allowedModules() {
    try {
      var tl = storeRef && storeRef.taskList && storeRef.taskList();
      return tl && tl.modules ? tl.modules : null;
    } catch (e) { return null; }
  }
  function same(a, b) { return String(a).trim().toLowerCase() === String(b).trim().toLowerCase(); }

  function follow(res, side) {
    var tasks = pick(res, "tasks");
    if (!Array.isArray(tasks) || !tasks.length || !storeRef) return;
    var from = pick(res, "module") || "auto";
    var mods = allowedModules();
    var claimed = {}; // module -> param the stock store will run from this response
    tasks.forEach(function (t) {
      if (!t || !t.module || t.param === undefined || t.param === "") return;
      var m = t.module, p = String(t.param);
      if (mods && mods.indexOf(m) < 0) return;
      if (results[m + "|" + p] || sideSeen[m + "|" + p.toLowerCase()]) return;
      var runs = taskexec().filter(function (r) { return r.module === m; });
      if (runs.some(function (r) { return same(r.param, p); })) return;
      if (!runs.length && !claimed[m]) {
        claimed[m] = p;
        // nothing ran for this module yet: the store takes it (its own card)
        if (side) storeRef.executeIfAllowed(m, p, from, 10);
        return;
      }
      if (claimed[m] && same(claimed[m], p)) return;
      sideSeen[m + "|" + p.toLowerCase()] = 1;
      sideQueue.push({ module: m, param: p, from: from, gen: generation });
    });
    pumpSide();
  }

  function api(path) { return "/api/" + path; }

  function pumpSide() {
    while (sideActive < SIDE_MAX && sideQueue.length) {
      var job = sideQueue.shift();
      if (job.gen !== generation) continue;
      sideActive++;
      runSide(job).then(done, done);
    }
    function done() { sideActive--; pumpSide(); }
  }

  function runSide(job) {
    var F0 = rawFetch || window.fetch;
    var body = { username: job.param, from: job.from };
    if (job.module === "dorks") body.dorks = "";
    return F0(api(job.module), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }).then(function (r) { return r.ok ? r.json() : null; }).then(function (sent) {
      if (!sent || !sent.task) return null;
      var tries = 0;
      var poll = function () {
        if (job.gen !== generation) return null;
        tries++;
        return F0(api("result/" + encodeURIComponent(sent.task) + "?wait=20")).then(function (r) {
          if (r.status === 504 && tries < 60) return poll();
          if (!r.ok) return null;
          return r.text().then(function (txt) { if (job.gen === generation) capture(api("result/" + sent.task), txt, true); });
        }, function () { return tries < 60 ? new Promise(function (ok) { setTimeout(ok, 3000); }).then(poll) : null; });
      };
      return poll();
    });
  }

  function capture(url, text, side) {
    if (!/\/result\//.test(url || "")) return;
    try {
      var body = JSON.parse(text);
      var res = body && body.result;
      if (Array.isArray(res)) {
        results[pick(res, "module") + "|" + pick(res, "param")] = res;
        toggleBlankCard(res);
        notify();
        follow(res, !!side);
      }
      recordEdges(res);
      queueRender();
      var item = parse(body && body.result, !!side);
      if (!item) return;
      var key = item.module + "|" + item.param;
      if (!feed[key]) order.push(key);
      feed[key] = item;
      queueRender();
    } catch (err) { /* not JSON / not a module result */ }
  }

  // Angular's HttpClient may use fetch() or XHR depending on the build:
  // hook both (read-only — responses are cloned, never modified).
  var rawFetch = null;
  if (window.fetch) {
    var F = window.fetch;
    rawFetch = function () { return F.apply(window, arguments); };
    window.fetch = function (input, init) {
      var url = typeof input === "string" ? input : (input && input.url) || "";
      var pr = F.apply(this, arguments);
      if (/\/api\/apikey/.test(url)) {
        return pr.then(function (res) {
          try { res.clone().json().then(rememberKeys, function () {}); } catch (e) { /* opaque */ }
          return res;
        });
      }
      if (!/\/result\//.test(url)) return pr;
      // Read a clone *before* handing the response to Angular: Angular
      // aborts the request once it has consumed the body, which would also
      // kill a clone read later. The tee keeps the original body intact.
      return pr.then(function (res) {
        if (!res || !res.ok) return res;
        var copy;
        try { copy = res.clone(); } catch (e) { return res; }
        return copy.text().then(function (txt) { capture(url, txt); return res; }, function () { return res; });
      });
    };
  }

  // XHR fallback (builds without withFetch()).
  var XO = XMLHttpRequest.prototype.open;
  var XS = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__veUrl = url;
    return XO.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    var xhr = this;
    if (/\/result\//.test(xhr.__veUrl || "")) {
      xhr.addEventListener("load", function () {
        if (xhr.status === 200 && (xhr.responseType === "" || xhr.responseType === "text")) capture(xhr.__veUrl, xhr.responseText);
        else if (xhr.status === 200 && xhr.responseType === "json") capture(xhr.__veUrl, JSON.stringify(xhr.response));
      });
    }
    return XS.apply(this, arguments);
  };

  // ------------------------------------------------------------------
  // Home dashboard (/principal), in place of the stock landing page.
  // Every figure on it is real: modules from /api/about, key counts from
  // /api/apikey, case figures from the result store above.
  // ------------------------------------------------------------------
  var KIND = {
    email: ["E-mail", "fa-at"], username: ["Username", "fa-user"],
    phone: ["Phone", "fa-phone"], wallet: ["Wallet", "fa-wallet"],
    domain: ["Domain", "fa-globe"], ip: ["IP address", "fa-server"],
  };
  var homeEl = null, homeInfo = { about: null, keys: null }, homeFetched = false;

  function go(url) {
    var svc = window.__otSearch;
    if (svc && svc.router) svc.router.navigateByUrl(url);
    else location.href = url;
  }

  function ago(t) {
    var s = Math.max(0, (Date.now() - t) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + " min ago";
    if (s < 86400) return Math.floor(s / 3600) + " h ago";
    return Math.floor(s / 86400) + " d ago";
  }

  function caseStats() {
    var ok = 0, down = 0, accounts = {}, found = [];
    var keys = Object.keys(results);
    keys.forEach(function (k) {
      var res = results[k];
      var raw = pick(res, "raw");
      var st = Array.isArray(raw) && raw[0] && raw[0].status ? String(raw[0].status).toLowerCase() : "ok";
      if (st === "ok") ok++; else down++;
      (pick(res, "profile") || []).forEach(function (p) {
        ((p && p.social) || []).forEach(function (s) {
          if (!s || !s.url) return;
          var key = String(s.url).toLowerCase().replace(/^https?:\/\/(www\.)?/, "").replace(/\/+$/, "");
          if (!accounts[key]) found.push({ name: s.name || key.split("/")[0], url: String(s.url), key: key });
          accounts[key] = 1;
        });
      });
    });
    return { queried: keys.length, ok: ok, down: down, accounts: found.length, found: found };
  }

  function kindSummary(terms) {
    if (!terms.length) return "";
    if (terms.length === 1) return KIND[kind(terms[0])][0];
    var n = {};
    terms.forEach(function (t) { var k = kind(t); n[k] = (n[k] || 0) + 1; });
    return terms.length + " selectors · " + Object.keys(n).map(function (k) {
      return n[k] + " " + KIND[k][0].toLowerCase() + (n[k] > 1 ? "s" : "");
    }).join(", ");
  }

  function homeShell() {
    return '<div class="ot-home-in">' +
      '<section class="ot-hero">' +
        '<div class="ot-hero-main">' +
          '<p class="ot-eyebrow">New investigation</p>' +
          '<h1 class="ot-hero-t">Start with one selector.<br><span class="ot-brush">Follow every lead.</span></h1>' +
          '<p class="ot-hero-s">An e-mail, a username, a phone number, a domain, an IP address or a crypto wallet. Give several, separated by commas, and they are investigated as one case.</p>' +
          '<form class="ot-q" id="ot-q" role="search" autocomplete="off">' +
            '<label class="ot-sr" for="ot-q-in">Selectors to investigate</label>' +
            '<i class="fas fa-magnifying-glass" aria-hidden="true"></i>' +
            '<input id="ot-q-in" type="text" spellcheck="false" autocapitalize="off" placeholder="name@example.com, handle, acme.com, 8.8.8.8, +90 5xx">' +
            '<span class="ot-q-kind" id="ot-q-kind" aria-live="polite"></span>' +
            '<button type="submit" class="ot-btn ot-btn-go">Investigate<i class="fas fa-arrow-right" aria-hidden="true"></i></button>' +
          '</form>' +
          '<p class="ot-q-more"><button type="button" class="ot-link" data-ot-adv>Advanced search</button>' +
            '<span aria-hidden="true">·</span><span>Press <kbd>/</kbd> anywhere to search</span></p>' +
          '<div class="ot-recent" id="ot-recent"></div>' +
        '</div>' +
        '<aside class="ot-case" id="ot-case" aria-label="Current case"></aside>' +
      '</section>' +
      '<section class="ot-stats" id="ot-stats" aria-label="Overview"></section>' +
      '<section class="ot-cover">' +
        '<header class="ot-sec-h"><h2>What gets checked</h2><p id="ot-cover-s">Loading the module list…</p></header>' +
        '<div class="ot-cover-grid" id="ot-cover"></div>' +
      '</section>' +
      '<footer class="ot-home-foot"><b>#OSINTforGood</b><span>Public sources only. Checks that would alert the person you search for are never run, and your keys and cookies stay on this machine.</span></footer>' +
    '</div>';
  }

  function renderCase() {
    var el = homeEl && homeEl.querySelector("#ot-case");
    if (!el) return;
    if (!roots.length && !Object.keys(results).length) {
      el.className = "ot-case ot-case-empty";
      el.innerHTML = '<p class="ot-case-k">Current case</p>' +
        '<img src="assets/images/osinttoys-mark-light.png" alt="" width="72" height="72">' +
        '<h2>No case open</h2><p>Your first search opens one. Results stay in this tab until you start the next search.</p>';
      return;
    }
    var s = caseStats(), t = caseTarget();
    el.className = "ot-case";
    var sels = roots.length ? roots : [t];
    el.innerHTML = '<p class="ot-case-k">Current case</p>' +
      '<ul class="ot-case-sel">' + sels.slice(0, 5).map(function (r) {
        var k = KIND[kind(r)];
        return '<li><i class="fas ' + k[1] + '" title="' + k[0] + '"></i><span>' + esc(r) + "</span></li>";
      }).join("") + (sels.length > 5 ? '<li class="ot-case-more">+' + (sels.length - 5) + " more</li>" : "") + "</ul>" +
      '<dl class="ot-case-nums">' +
        "<div><dt>Answered</dt><dd>" + s.ok + "</dd></div>" +
        "<div><dt>Unreachable</dt><dd" + (s.down ? ' class="ot-bad"' : "") + ">" + s.down + "</dd></div>" +
        "<div><dt>Accounts</dt><dd>" + s.accounts + "</dd></div>" +
      "</dl>" +
      (s.found.length ? '<ul class="ot-case-found">' + s.found.slice(0, 6).map(function (a) {
        var url = safeUrl(a.url);
        return "<li><b>" + esc(a.name) + "</b>" + (url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(a.key) + "</a>" : "") + "</li>";
      }).join("") + (s.found.length > 6 ? '<li class="ot-case-more">+' + (s.found.length - 6) + " more on the Identity page</li>" : "") + "</ul>" : "") +
      '<div class="ot-case-go">' +
        '<button type="button" class="ot-btn ot-btn-soft" data-ot-go="/gatherer"><i class="fas fa-satellite-dish"></i>Results</button>' +
        '<button type="button" class="ot-btn ot-btn-soft" data-ot-go="/profile"><i class="fas fa-fingerprint"></i>Identity</button>' +
        '<button type="button" class="ot-btn ot-btn-soft" data-ot-go="/graph"><i class="fas fa-circle-nodes"></i>Graph</button>' +
      "</div>" +
      (t ? '<p class="ot-case-x"><span>Export</span>' + ["pdf", "html", "json", "stix", "csv"].map(function (f) {
        return '<a href="/api/export/' + encodeURIComponent(t) + "?format=" + f + '" target="_blank" rel="noopener">' + f.toUpperCase() + "</a>";
      }).join("") + "</p>" : "");
  }

  function renderStats() {
    var el = homeEl && homeEl.querySelector("#ot-stats");
    if (!el) return;
    var a = homeInfo.about, keys = homeInfo.keys, s = caseStats();
    var setKeys = keys ? keys.filter(function (k) { return k && String(k.key || "").trim(); }).length : null;
    function tile(label, value, note, go) {
      return '<div class="ot-stat' + (go ? " ot-stat-go" : "") + '"' + (go ? ' role="link" tabindex="0" data-ot-go="' + go + '"' : "") + ">" +
        "<p>" + label + "</p><b>" + value + "</b><span>" + note + "</span></div>";
    }
    el.innerHTML =
      tile("Modules", a ? a.modules.length : "–", a ? "sources ready to query" : "reading /api/about…", "/about") +
      tile("API keys", setKeys === null ? "–" : setKeys + '<small>/' + keys.length + "</small>",
        setKeys === null ? "reading key store…" : (setKeys ? "keys and sessions set" : "add keys to unlock more sources"), "/apikeys") +
      tile("Sources answered", s.ok, s.queried ? "of " + s.queried + " queried in this case" : "no case yet", s.queried ? "/gatherer" : "") +
      tile("Accounts found", s.accounts, s.accounts ? "unique profile URLs" : "across every source", s.accounts ? "/profile" : "");
  }

  function renderCover() {
    var el = homeEl && homeEl.querySelector("#ot-cover");
    var sub = homeEl && homeEl.querySelector("#ot-cover-s");
    if (!el || !homeInfo.about) return;
    var have = {};
    homeInfo.about.modules.forEach(function (m) { have[m.name] = m.summary || ""; });
    sub.textContent = homeInfo.about.modules.length + " modules run in parallel; every lead they return is checked again, two steps deep.";
    el.innerHTML = GROUPS.map(function (g) {
      var list = g[2].filter(function (m) { return have[m] !== undefined; });
      if (!list.length) return "";
      return '<div class="ot-cov"><h3><i class="fas ' + g[1] + '"></i>' + esc(g[0]) + "<b>" + list.length + "</b></h3><p>" +
        list.map(function (m) { return '<span title="' + esc(have[m]) + '">' + esc(LABEL[m] || m) + "</span>"; }).join("") + "</p></div>";
    }).join("");
  }

  function renderRecent() {
    var el = homeEl && homeEl.querySelector("#ot-recent");
    if (!el) return;
    var list = recent();
    if (!list.length) { el.innerHTML = ""; return; }
    el.innerHTML = '<p class="ot-recent-h"><span>Recent</span><button type="button" class="ot-link" data-ot-forget>Clear</button></p><ul>' +
      list.map(function (r) {
        return '<li><button type="button" data-ot-search="' + esc(r.q) + '" title="Search again"><span>' + esc(r.q) + "</span><small>" + ago(r.t) + "</small></button></li>";
      }).join("") + "</ul>";
  }

  function renderHome() {
    renderCase(); renderStats(); renderCover(); renderRecent();
  }

  function loadHomeInfo() {
    if (homeFetched) return;
    homeFetched = true;
    var F0 = rawFetch || window.fetch;
    F0("/api/about").then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (d && Array.isArray(d.modules)) { homeInfo.about = d; aboutData = aboutData || d; renderStats(); renderCover(); }
    }, function () { homeFetched = false; });
    F0("/api/apikey", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })
      .then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
        var list = d && Array.isArray(d.keys) ? d.keys : null;
        if (list) { homeInfo.keys = list; renderStats(); }
      }, function () { /* key store unavailable */ });
  }

  function homeMount() {
    var host = document.querySelector("ott-principal-page");
    if (!host) { homeEl = null; return; }
    if (host.querySelector("#ot-home")) return;
    homeEl = document.createElement("div");
    homeEl.id = "ot-home";
    homeEl.innerHTML = homeShell();
    host.appendChild(homeEl);
    var input = homeEl.querySelector("#ot-q-in"), chip = homeEl.querySelector("#ot-q-kind");
    input.addEventListener("input", function () {
      var s = kindSummary(splitTerms(input.value));
      chip.textContent = s;
      chip.hidden = !s;
    });
    chip.hidden = true;
    homeEl.querySelector("#ot-q").addEventListener("submit", function (ev) {
      ev.preventDefault();
      if (splitTerms(input.value).length) search(input.value);
      else input.focus();
    });
    homeEl.addEventListener("click", function (ev) {
      var t = ev.target.closest && ev.target.closest("[data-ot-go],[data-ot-adv],[data-ot-forget]");
      if (!t) return;
      if (t.hasAttribute("data-ot-go")) go(t.getAttribute("data-ot-go"));
      else if (t.hasAttribute("data-ot-forget")) { forget(); renderRecent(); }
      else if (window.__otSearch) window.__otSearch.openAdvanced();
    });
    homeEl.addEventListener("keydown", function (ev) {
      var t = ev.target;
      if ((ev.key === "Enter" || ev.key === " ") && t.classList && t.classList.contains("ot-stat-go")) {
        ev.preventDefault(); go(t.getAttribute("data-ot-go"));
      }
    });
    renderHome();
    loadHomeInfo();
    if (root.classList.contains("ot-nosplash")) input.focus({ preventScroll: true });
  }

  listeners.push(function () { if (homeEl && homeEl.isConnected) { renderCase(); renderStats(); } });

  // "/" opens the search from anywhere (the dashboard input on Home).
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "/" || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    var t = ev.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    ev.preventDefault();
    var input = document.getElementById("ot-q-in");
    if (input) input.focus(); else search();
  });

  // ------------------------------------------------------------------
  // Relationship graph page (/graph). Libraries load on first visit.
  // ------------------------------------------------------------------
  var GRAPH_ASSETS = [
    "assets/graph/cytoscape.min.js",
    "assets/graph/layout-base.js",
    "assets/graph/cose-base.js",
    "assets/graph/cytoscape-fcose.js",
    "graph.js",
  ];
  var graphLoading = null;

  function loadScript(src) {
    return new Promise(function (resolve, reject) {
      var s = document.createElement("script");
      s.src = src;
      s.onload = resolve;
      s.onerror = function () { reject(new Error("could not load " + src)); };
      document.head.appendChild(s);
    });
  }

  function loadGraph() {
    if (!graphLoading) {
      // the UMD bundles must not see an AMD loader
      var savedDefine = window.define;
      window.define = undefined;
      graphLoading = GRAPH_ASSETS.reduce(function (p, src) {
        return p.then(function () { return loadScript(src); });
      }, Promise.resolve()).then(function () {
        window.define = savedDefine;
      }, function (err) {
        window.define = savedDefine;
        graphLoading = null;
        throw err;
      });
    }
    return graphLoading;
  }

  function onRoute() {
    var onAbout = /^\/about\/?$/.test(location.pathname);
    document.documentElement.classList.toggle("ot-on-about", onAbout);
    if (onAbout) showAbout(); else hideAbout();
    var onGraph = /^\/graph\/?$/.test(location.pathname);
    document.documentElement.classList.toggle("ot-on-graph", onGraph);
    if (onGraph) {
      loadGraph().then(function () {
        if (window.__osinttoysGraph) window.__osinttoysGraph.show();
      }, function (err) {
        if (window.console) console.error(err);
      });
    } else if (window.__osinttoysGraph) {
      window.__osinttoysGraph.hide();
    }
  }

  ["pushState", "replaceState"].forEach(function (fn) {
    var orig = history[fn];
    history[fn] = function () {
      var out = orig.apply(this, arguments);
      setTimeout(onRoute, 0);
      return out;
    };
  });
  window.addEventListener("popstate", onRoute);

  // Re-attach after Angular re-renders the Gatherer / Home page.
  // A scan re-renders the page dozens of times a second; the attach checks
  // run at most once per frame, and only the ones the current page needs.
  // Identity page: plain lists where the stock page draws word clouds, no
  // repeated values, and the searched selector as title when no name is known.
  var CLOUDS = {
    "Possible Names": "names", "Possible Usernames": "usernames",
    "Possible Organizations": "organizations", "Possible Locations": "locations",
  };
  function norm(v) { return String(v || "").trim().toLowerCase().replace(/\s+/g, " "); }
  // "." or "Unknown" or a bot check is not a finding
  var BLANK = /^(unknown|none|null|n\/a|undefined|nan|checking your browser.*|just a moment.*)$/i;
  function says(v) { return /[\p{L}\p{N}]/u.test(v) && !BLANK.test(v); }
  function setText(node, html) { if (node.__ot !== html) { node.__ot = html; node.innerHTML = html; } }

  function tidyProfile() {
    var page = document.querySelector("ott-profile-page");
    if (!page) return;
    var store = window.__otProfile;
    page.querySelectorAll("ott-profile-data ott-card").forEach(function (card) {
      var title = card.querySelector(".card-title");
      var key = title && CLOUDS[title.textContent.trim()];
      var cloud = card.querySelector(".cloud-container");
      if (key && cloud && store && typeof store[key] === "function") {
        var by = {}, rows = [];
        store[key]().forEach(function (v) {
          var id = norm(v.label);
          if (!says(id)) return;
          if (!by[id]) { by[id] = { label: String(v.label).trim(), from: [] }; rows.push(by[id]); }
          if (v.source && by[id].from.indexOf(v.source) < 0) by[id].from.push(v.source);
        });
        rows.sort(function (a, b) { return b.from.length - a.from.length; });
        var list = card.querySelector(".ot-vals");
        if (!list) {
          list = document.createElement("ul");
          list.className = "ot-vals";
          cloud.parentNode.insertBefore(list, cloud);
          cloud.style.display = "none";
        }
        setText(list, rows.map(function (r) {
          return "<li><span>" + esc(r.label) + "</span>" + (r.from.length > 1 ? "<b>" + r.from.length + " sources</b>" : "") + "</li>";
        }).join(""));
      }
      var seen = {};
      card.querySelectorAll(".labeled-item").forEach(function (li) {
        var v = norm(li.textContent), twin = !!seen[v] || v === "0";
        seen[v] = 1;
        if (li.hidden !== twin) li.hidden = twin;
      });
      // nothing left to show: no empty card
      var items = card.querySelectorAll(".labeled-item, .ot-vals li");
      var bare = !!card.querySelector(".labeled-list, .ot-vals") && !Array.prototype.some.call(items, function (li) { return !li.hidden; });
      var shown = bare ? "none" : "";
      if (card.style.display !== shown) card.style.display = shown;
    });
    var box = page.querySelector(".profile-summary");
    if (!box || !roots.length) return;
    var own = box.querySelector(".ot-who");
    if (box.querySelector(".profile-name")) { if (own) own.remove(); }
    else {
      if (!own) { own = document.createElement("h2"); own.className = "ot-who"; box.insertBefore(own, box.firstChild); }
      setText(own, esc(roots.join(", ")));
    }
    var k = kind(roots[0]), mark = page.querySelector(".avatar-placeholder i");
    var cls = k === "domain" ? "fas fa-globe" : k === "ip" ? "fas fa-server" : "";
    if (mark && cls && mark.className !== cls) mark.className = cls;
  }

  var attachQueued = false;
  function attach() {
    attachQueued = false;
    var path = location.pathname;
    if (/^\/(principal)?\/?$/.test(path)) homeMount(); else homeEl = null;
    if (/^\/apikeys/.test(path)) keyAreas();
    if (/^\/profile/.test(path)) tidyProfile();
    if (document.querySelector("ott-advance-search-overlay")) advancedMore();
    if (/^\/gatherer/.test(path)) {
      reportButton();
      if (!document.getElementById("ot-feed")) queueRender();
    }
  }
  function watch() {
    new MutationObserver(function () {
      if (attachQueued) return;
      attachQueued = true;
      (window.requestAnimationFrame || setTimeout)(attach);
    }).observe(document.body, { childList: true, subtree: true });
  }
  // ------------------------------------------------------------------
  // Report button: the toolbar's (disabled) "Report" now downloads the PDF
  // ------------------------------------------------------------------
  function caseTarget() {
    if (roots.length) return roots[0];
    var keys = Object.keys(results);
    return keys.length ? keys[0].split("|").slice(1).join("|") : "";
  }
  function downloadReport(fmt) {
    var t = caseTarget();
    if (!t) return;
    var a = document.createElement("a");
    a.href = "/api/export/" + encodeURIComponent(t) + "?format=" + (fmt || "pdf");
    a.target = "_blank";
    a.rel = "noopener";
    document.body.appendChild(a); a.click(); a.remove();
  }
  function reportButton() {
    var b = document.querySelector('button.toolbar-action[title^="Generate report"]');
    if (!b || b.__ve) return;
    b.__ve = true;
    b.removeAttribute("disabled");
    b.disabled = false;
    b.title = "Download the PDF report (all sources, correlated)";
    b.classList.add("ot-report-btn");
    b.addEventListener("click", function (ev) { ev.preventDefault(); downloadReport("pdf"); });
  }

  // ------------------------------------------------------------------
  // Advanced search: phone number(s) and any number of extra selectors,
  // all investigated together with the e-mail and username of the form.
  // ------------------------------------------------------------------
  function advancedMore() {
    var groups = document.querySelectorAll(".adv-body .primary-field-group");
    if (groups.length < 2 || document.querySelector(".ot-adv-more")) return;
    var box = document.createElement("div");
    box.className = "ot-adv-more";
    box.innerHTML =
      '<div class="ot-adv-div"><span>Phone \u00b7 more selectors</span></div>' +
      '<div class="ot-adv-row"><i class="fas fa-phone"></i><input type="text" class="ot-adv-in" id="ot-adv-phone" autocomplete="off" ' +
      'placeholder="Phone number in international format, e.g. +90 532 123 45 67"></div>' +
      '<div class="ot-adv-row"><i class="fas fa-layer-group"></i><textarea class="ot-adv-in" id="ot-adv-extra" rows="2" spellcheck="false" ' +
      'placeholder="More e-mails, usernames, phones or wallets \u2014 one per line or comma separated. All of them are investigated together."></textarea></div>' +
      '<p class="ot-adv-hint" id="ot-adv-hint"></p>';
    groups[1].parentNode.insertBefore(box, groups[1].nextSibling);
    var hint = box.querySelector("#ot-adv-hint");
    var update = function () {
      var terms = advancedTerms();
      var kinds = {};
      terms.forEach(function (t) { var k = kind(t); kinds[k] = (kinds[k] || 0) + 1; });
      hint.textContent = terms.length ? terms.length + " extra selector" + (terms.length > 1 ? "s" : "") + ": " +
        Object.keys(kinds).map(function (k) { return kinds[k] + " " + k; }).join(", ") : "";
    };
    box.addEventListener("input", update);
    box.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" && (ev.target.id === "ot-adv-phone" || ev.ctrlKey || ev.metaKey)) {
        ev.preventDefault();
        var go = document.querySelector(".adv-footer .search-btn");
        if (go) go.click();
      }
    });
  }

  function advancedTerms() {
    var p = document.getElementById("ot-adv-phone"), x = document.getElementById("ot-adv-extra");
    return splitTerms([p ? p.value : "", x ? x.value : ""].join("\n"));
  }

  // Runs before Angular's own click handler (capture phase).
  document.addEventListener("click", function (ev) {
    var btn = ev.target && ev.target.closest && ev.target.closest(".adv-footer .search-btn");
    if (!btn) return;
    var terms = advancedTerms();
    var user = document.querySelector('.adv-body .primary-field-group input.adv-input:not([placeholder="Email"])');
    var mail = document.querySelector('.adv-body input.adv-input[placeholder="Email"]');
    // the form needs an e-mail or a username to start: lend it the first term
    if (terms.length && user && !user.value.trim() && !(mail && mail.value.trim())) {
      // prefer a username (it fans out widest), then an e-mail, then anything
      var pickIdx = terms.findIndex(function (t) { return kind(t) === "username"; });
      if (pickIdx < 0) pickIdx = terms.findIndex(function (t) { return kind(t) === "email"; });
      if (pickIdx < 0) pickIdx = 0;
      var first = terms.splice(pickIdx, 1)[0];
      var target = kind(first) === "email" && mail ? mail : user;
      target.value = first;
      target.dispatchEvent(new Event("input", { bubbles: true }));
    }
    extras = terms;
  }, true);

  // ------------------------------------------------------------------
  // API keys page: multi-line editors for lists and cookie boxes
  // ------------------------------------------------------------------
  var keyCache = {};
  var MULTILINE = {
    proxy_list: "One proxy per line, e.g.\nhttp://user:pass@10.0.0.5:8080\nsocks5://127.0.0.1:9050\ntor",
    proxy_hosts: "One host per line (only these sites go through the proxies), e.g.\ninstagram.com\nx.com",
  };
  function rememberKeys(body) {
    var list = Array.isArray(body) ? body : (body && Array.isArray(body.keys) ? body.keys : []);
    list.forEach(function (k) { if (k && k.name) keyCache[k.name] = k.key || ""; });
  }
  function keyAreas() {
    document.querySelectorAll(".keys-row").forEach(function (row) {
      var nameEl = row.querySelector(".name-col");
      var name = nameEl ? nameEl.textContent.trim() : "";
      var multi = MULTILINE[name] !== undefined || /_cookies$/.test(name);
      if (!multi) return;
      row.classList.add("ot-multi");
      // read-only view keeps the line breaks: remember them for editing
      var shown = row.querySelector(".key-value");
      if (shown && !shown.classList.contains("empty")) keyCache[name] = shown.textContent.replace(/^\s+|\s+$/g, "");
      else if (shown) keyCache[name] = "";
      var input = row.querySelector("input.key-input");
      if (!input || input.__veArea) return;
      var ta = document.createElement("textarea");
      ta.className = "ot-key-area";
      ta.rows = /_cookies$/.test(name) ? 6 : 5;
      ta.spellcheck = false;
      ta.placeholder = MULTILINE[name] || "Paste the Cookie-Editor JSON export, or name=value; name=value";
      ta.value = keyCache[name] !== undefined ? keyCache[name] : input.value;
      input.__veArea = ta;
      // Angular reads event.target.value: serve it from the textarea so the
      // line breaks survive (an <input> drops them).
      Object.defineProperty(input, "value", {
        configurable: true,
        get: function () { return ta.value; },
        set: function (v) { if (v !== ta.value && v !== ta.value.replace(/\n/g, "")) ta.value = v; },
      });
      input.style.display = "none";
      input.parentNode.insertBefore(ta, input.nextSibling);
      var push = function () { input.dispatchEvent(new Event("input", { bubbles: true })); };
      ta.addEventListener("input", push);
      ta.addEventListener("keydown", function (ev) {
        var save = row.querySelector(".save-btn"), cancel = row.querySelector(".cancel-btn");
        if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey) && save) { ev.preventDefault(); push(); save.click(); }
        if (ev.key === "Escape" && cancel) { ev.preventDefault(); cancel.click(); }
      });
      push();
      setTimeout(function () { ta.focus(); }, 0);
    });
  }

  // ------------------------------------------------------------------
  // About page (/about)
  // ------------------------------------------------------------------
  var GROUPS = [
    ["Usernames", "fa-user-astronaut", ["maigret", "userscanner", "sherlock", "whatsmyname", "darksherlock", "socialscan", "usersearch"]],
    ["E-mail", "fa-envelope-open-text", ["holehe", "emailreg", "emailrep", "gravatar", "pgp", "leaks", "leaklookup", "hudsonrock", "peopledatalabs"]],
    ["Platforms", "fa-share-nodes", ["github", "gitlab", "twitter", "instagram", "linkedin", "tiktok", "reddit", "keybase", "mastodon", "youtube", "twitch", "spotify", "telegram", "steam", "bluesky", "hackernews", "stackexchange", "kick", "snapchat", "venmo"]],
    ["Domains and companies", "fa-globe", ["domaininfo", "ipinfo", "crosslinked", "gitsniff"]],
    ["Phone and wallets", "fa-mobile-screen", ["phone", "crypto"]],
    ["Web and dark web", "fa-spider", ["search", "dorks", "wayback", "ahmia", "darkweb"]],
    ["Analysis", "fa-diagram-project", ["crossref"]],
  ];
  var TOOLS = [
    ["maigret", "MIT", "https://github.com/soxoj/maigret"],
    ["user-scanner", "MIT", "https://github.com/kaifcodec/user-scanner"],
    ["holehe", "GPL-3.0", "https://github.com/megadose/holehe"],
    ["GitSniff", "MIT", "https://github.com/Reginald-Gillespie/GitSniff"],
    ["CrossLinked", "GPL-3.0", "https://github.com/m8sec/CrossLinked"],
    ["dark-sherlock", "MIT", "https://github.com/banaxou/dark-sherlock"],
    ["WhatsMyName", "CC BY-SA 4.0", "https://github.com/WebBreacher/WhatsMyName"],
    ["phonenumbers", "Apache-2.0", "https://github.com/daviddrysdale/python-phonenumbers"],
    ["Cytoscape.js + fCoSE", "MIT", "https://js.cytoscape.org"],
    ["FastAPI, Celery, Redis", "MIT / BSD", "https://fastapi.tiangolo.com"],
  ];
  var aboutEl = null, aboutData = null;

  function position(el) {
    var sb = document.querySelector(".layout-sidebar");
    var left = 0;
    if (sb) { var r = sb.getBoundingClientRect(); if (r.width > 0 && r.right < window.innerWidth * 0.6) left = r.right; }
    var header = document.querySelector(".layout-header, ott-header");
    var footer = document.querySelector(".layout-footer, ott-footer");
    var fr = footer && footer.getBoundingClientRect();
    el.style.left = left + "px";
    el.style.top = (header ? Math.max(0, header.getBoundingClientRect().bottom) : 56) + "px";
    el.style.bottom = (fr && fr.height && fr.top < window.innerHeight ? window.innerHeight - fr.top : 0) + "px";
  }

  function aboutHtml(d) {
    var have = {};
    (d.modules || []).forEach(function (m) { have[m.name] = m.summary; });
    var used = {};
    var h = '<div class="ot-about-in">' +
      '<header class="ot-ab-head"><img src="assets/images/logo.png" alt="OSINTToys" height="96">' +
      '<div><p class="ot-ab-tag">#OSINTforGood</p><p>Identity investigation and OSINT correlation</p>' +
      '<p class="ot-ab-ver">' + Object.keys(have).length + " modules</p></div></header>" +
      '<section class="ot-ab-card ot-ab-org"><img src="assets/images/osint-community.png" alt="OSINT Community" height="56">' +
      "<div><h2>OSINT Community</h2><p>OSINTToys is an OSINT Community project: an open tool for people who investigate with public information " +
      "and use it for good. Follow the community for news, and send ideas or problems through GitHub.</p></div>" +
      '<p class="ot-ab-links">' +
      '<a href="https://www.linkedin.com/company/osintcommunity" target="_blank" rel="noopener noreferrer"><i class="fab fa-linkedin" aria-hidden="true"></i>LinkedIn</a>' +
      '<a href="https://osint.community/" target="_blank" rel="noopener noreferrer"><i class="fas fa-globe" aria-hidden="true"></i>osint.community</a>' +
      '<a href="https://github.com/osintcommunity" target="_blank" rel="noopener noreferrer"><i class="fab fa-github" aria-hidden="true"></i>GitHub</a></p></section>' +
      '<section class="ot-ab-card"><h2>What it does</h2><p>Give it an e-mail address, a username, a phone number, a domain, an IP address or a wallet. ' +
      "OSINTToys checks them across public sources, follows the leads it finds (a commit e-mail, a linked account, a phone in a bio) " +
      "up to two steps deep, and correlates everything into one identity: accounts with a confidence grade, names, places, a timeline, " +
      "a relationship graph and a report you can export.</p></section>" +
      '<section class="ot-ab-card"><h2>Modules</h2><div class="ot-ab-groups">';
    GROUPS.forEach(function (g) {
      var list = g[2].filter(function (m) { return have[m] !== undefined; });
      if (!list.length) return;
      h += '<div class="ot-ab-group"><h3><i class="fas ' + g[1] + '"></i>' + esc(g[0]) + "<b>" + list.length + "</b></h3><ul>" +
        list.map(function (m) { used[m] = 1; return '<li title="' + esc(have[m]) + '"><span>' + esc(LABEL[m] || m) + "</span><small>" + esc(have[m]) + "</small></li>"; }).join("") + "</ul></div>";
    });
    var rest = Object.keys(have).filter(function (m) { return !used[m]; });
    if (rest.length) {
      h += '<div class="ot-ab-group"><h3><i class="fas fa-puzzle-piece"></i>Other<b>' + rest.length + "</b></h3><ul>" +
        rest.map(function (m) { return '<li><span>' + esc(LABEL[m] || m) + "</span><small>" + esc(have[m]) + "</small></li>"; }).join("") + "</ul></div>";
    }
    h += "</div></section>" +
      '<section class="ot-ab-card"><h2>Open-source tools inside</h2><ul class="ot-ab-tools">' +
      TOOLS.map(function (t) { return '<li><a href="' + esc(t[2]) + '" target="_blank" rel="noopener noreferrer">' + esc(t[0]) + "</a><span>" + esc(t[1]) + "</span></li>"; }).join("") +
      '</ul><p class="ot-ab-note">Licences and notices ship with the package (NOTICE, CREDITS.md).</p></section>' +
      '<section class="ot-ab-card ot-ab-legal"><h2>Responsible use</h2><p>Public sources only. Checks that would notify the person being searched are never run, ' +
      "and your API keys and cookies stay on this machine. Use it within the law and the terms of the sites it reads.</p></section>" +
      '<footer class="ot-ab-by"><span class="ot-ab-pw">Powered by<img src="assets/images/osint-community.png" alt="OSINT Community" height="34"></span></footer></div>';
    return h;
  }

  function showAbout() {
    if (!aboutEl) {
      aboutEl = document.createElement("section");
      aboutEl.id = "ot-about";
      aboutEl.setAttribute("aria-label", "About OSINTToys");
      document.body.appendChild(aboutEl);
      window.addEventListener("resize", function () { if (!aboutEl.hidden) position(aboutEl); });
    }
    aboutEl.hidden = false;
    position(aboutEl);
    var render = function (d) { aboutData = d; aboutEl.innerHTML = aboutHtml(d); };
    if (aboutData) render(aboutData);
    else {
      aboutEl.innerHTML = '<div class="ot-about-in"><p class="ot-ab-note">Loading\u2026</p></div>';
      (rawFetch || window.fetch)("/api/about").then(function (r) { return r.json(); }).then(render, function () {
        render({ version: "", modules: [] });
      });
    }
  }
  function hideAbout() { if (aboutEl) aboutEl.hidden = true; }

  // results kept from before a reload go back into the feed
  Object.keys(results).forEach(function (k) {
    var item = parse(results[k]);
    recordEdges(results[k]);
    toggleBlankCard(results[k]);
    if (item) { if (!feed[k]) order.push(k); feed[k] = item; }
  });

  function boot() { startSplash(); watch(); onRoute(); }
  if (document.body) boot();
  else document.addEventListener("DOMContentLoaded", boot);

  window.__osinttoys = {
    kind: kind, form: form, extend: extend, reset: resetFeed, search: search, report: downloadReport,
    reverseLinks: reverseLinks, label: function (m) { return LABEL[m] || m; },
    catLabel: function (c) { return CAT_LABEL[c] || c; },
    state: function () { return { results: results, roots: roots.slice() }; },
    subscribe: function (fn) { listeners.push(fn); },
    USERNAME_MODULES: USERNAME_MODULES, EMAIL_MODULES: EMAIL_MODULES,
  };
})();
