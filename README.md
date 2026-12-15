<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="imgs/osinttoys-logo-light.png">
    <img src="imgs/osinttoys-logo.png" width="320" alt="OSINTToys">
  </picture>
</p>
<p align="center"><code>#OSINTforGood</code></p>

OSINTToys is an investigation tool for OSINT and CTI work. Give it an e-mail,
username, phone number, domain, IP address or crypto wallet. It queries 47
sources in parallel, follows the leads they return, and combines everything into
one profile, one relationship graph and one report.

<p align="center"><img src="imgs/osinttoys-dashboard.png" alt="OSINTToys dashboard"></p>

## Install

You need Linux or macOS, Python 3.11+ and git.

```shell
git clone https://github.com/osintcommunity/osinttoys
cd osinttoys
./osinttoys doctor
```

The first run downloads about 700 MB into the folder (`.venv`). On a slow
connection this can take 10 minutes; if it is interrupted, run the command again
and it continues. `doctor` then checks that nothing is missing.

## Run

**Web UI**

```shell
./osinttoys serve        # then open http://127.0.0.1:4300
```

Type a selector into the search box and press Enter. Several selectors separated
by commas are investigated as one case. Redis is used when available; without it,
a built-in local queue takes over.

**Terminal**

```shell
./osinttoys scan johndoe
./osinttoys scan -e john.doe@example.com -x html,pdf --outdir case/
./osinttoys scan example.com   # owner, DNS, subdomains, mail security, exposure
./osinttoys scan 8.8.8.8       # network, location, open ports, reputation
./osinttoys modules      # list the sources
```

**Docker**

```shell
cp -n backend/factories/apikeys_default.json backend/factories/apikeys.json
docker compose up -d     # then open http://localhost:4300
```

## Example

Results for `johndoe@gmail.com`, a placeholder address that appears in many
breaches: where it is registered, the breaches it appears in and what they
exposed.

<p align="center"><img src="imgs/osinttoys-results.png" alt="Results for johndoe@gmail.com"></p>

## How it works

1. The type of each selector is detected automatically.
2. The matching sources run in parallel.
3. New leads, such as an e-mail in a commit or a linked account, are searched too,
   up to two steps deep.
4. Results are cross-checked: an account is confirmed when three independent
   sources or the platform itself report it, likely with two, and a candidate
   with one.

**Relationship graph** (fictional person)

<p align="center"><img src="imgs/osinttoys-graph.png" alt="Relationship graph"></p>

**Report** (fictional person)

<p align="center"><img src="imgs/osinttoys-report.png" alt="HTML report of a fictional case"></p>

Cases can be exported as PDF, HTML, STIX 2.1, GraphML, CSV or JSON. The PDF and
HTML reports list the accounts, the sites an e-mail is registered on, every breach
with the data it exposed, infostealer infections, places and a timeline.

## API keys

Most sources work without a key. To unlock the others, open **API keys** in the
sidebar, fill in what you have and press *Update keys*.

LinkedIn, Instagram, X and TikTok need session cookies: see
[docs/COOKIES.md](docs/COOKIES.md).

The web UI has no login and shows your saved keys, so keep it on localhost.

## Responsible use

Investigate only people and organisations you are authorised to. A matching
username does not prove that two accounts belong to the same person.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE), [NOTICE](NOTICE) and
[CREDITS](CREDITS.md).

---

<p align="center">
  <b>Powered by OSINT Community</b><br>
  <code>#OSINTforGood</code><br><br>
  <img src="imgs/osint-community.jpg" width="220" alt="OSINT Community"><br><br>
  <a href="https://www.linkedin.com/company/osintcommunity">LinkedIn</a> ·
  <a href="https://osint.community/">osint.community</a>
</p>
