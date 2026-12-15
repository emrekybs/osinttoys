#!/usr/bin/env python
"""GitLab module: public profile from the GitLab users API (no token needed)."""

import argparse
import contextlib
import json

import requests
from factories.module_kit import assemble_account
from factories.task_wrapper import module_task

API = "https://gitlab.com/api/v4/users"


def _get(url, params=None):
    resp = requests.get(url, params=params, timeout=30)
    if resp.status_code == 429:
        raise Exception("warn: GitLab rate limit reached, try again later")
    resp.raise_for_status()
    return resp.json()


@module_task(module_name="gitlab")
def p_gitlab(param):
    """Task of Celery that reads a GitLab user."""
    username = param.split("@")[0] if "@" in param else param
    found = _get(API, {"username": username})
    if not found:
        raise Exception("warn: User not found on GitLab")
    user = found[0]
    # bio, location, links: GitLab may refuse these to anonymous callers
    with contextlib.suppress(requests.RequestException):
        user = {**user, **_get(f"{API}/{user['id']}")}

    email = user.get("public_email")
    return assemble_account(
        module="gitlab",
        param=param,
        platform="gitlab",
        handle=user["username"],
        url=user.get("web_url"),
        name=user.get("name"),
        bio=user.get("bio"),
        location=user.get("location"),
        avatar=user.get("avatar_url"),
        created=user.get("created_at"),
        emails=[email] if email else [],
        facts=[
            ("Organisation", user.get("organization"), "fas fa-building"),
            ("Job title", user.get("job_title"), "fas fa-briefcase"),
            ("Website", user.get("website_url"), "fas fa-link"),
            ("State", user.get("state"), "fas fa-circle-info"),
        ],
        raw=user,
        text_for_selectors=user.get("bio") or "",
    )


t_gitlab = p_gitlab

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("username")
    print(json.dumps(t_gitlab(ap.parse_args().username, dev_mode=False), indent=2))
