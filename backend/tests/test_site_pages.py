"""Pages of a site must not be investigated as if they were people."""

import pytest
from factories.fontcheat import search_icon_5
from factories.helpers import analize_rrss
from factories.identity import socials_to_profile, socials_to_tasks
from factories.links import is_site_page, profile_from_url


@pytest.mark.parametrize(
    "platform,handle",
    [("github", "readme"), ("github", "site-policy"), ("twitter", "business")],
)
def test_site_pages_are_not_followed(platform, handle):
    social = [{"platform": platform, "handle": handle, "url": ""}]
    assert is_site_page(platform, handle)
    assert socials_to_tasks(social) == [] and socials_to_profile(social, "t") == []
    assert profile_from_url(f"https://{platform}.com/{handle}") is None


def test_people_are_still_followed():
    social = [{"platform": "github", "handle": "octocat", "url": ""}]
    assert socials_to_tasks(social) == [{"module": "github", "param": "octocat"}]
    # only a page name on the sites that have that page
    assert not is_site_page("telegram", "business")


def test_missing_bio_does_not_crash():
    assert analize_rrss(None)["tasks"] == []


def test_fallback_icons_are_solid():
    assert search_icon_5("dot-circle") == "fas fa-dot-circle"
    assert search_icon_5("twitter") == "fab fa-twitter"
