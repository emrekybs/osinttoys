# Session cookies

A few sources (LinkedIn, Instagram, X/Twitter, TikTok) show little or nothing to
logged-out visitors. They work better with the cookies of an account you own.
Everything else runs without them.

Use a secondary account: automated requests can get an account limited.

## In the web UI

1. Log in to the site in your browser.
2. Export its cookies as JSON with the Cookie-Editor extension.
3. Open **API keys** and paste the JSON into the matching field, then save:

| Site | Field |
|---|---|
| LinkedIn | `linkedin_cookies` |
| Instagram | `instagram_cookies` |
| X / Twitter | `twitter_cookies` |
| TikTok | `tiktok_cookies` |

## From the command line (Docker setup)

Needs [just](https://github.com/casey/just), and `./osinttoys doctor` run once.

```shell
just cookies-import linkedin ~/linkedin_export.json   # an exported file
just cookies-grab linkedin linkedin.com firefox       # straight from a browser
```

Close the browser before `cookies-grab`: a running browser locks its cookie
database.

## If a source starts failing

Cookies expire. Log in again, export again and replace the old value.

Cookies are as sensitive as passwords. They stay on your machine
(`~/.config/osinttoys`, or `backend/cookies/` and `backend/factories/apikeys.json`
with Docker) and are ignored by git.
