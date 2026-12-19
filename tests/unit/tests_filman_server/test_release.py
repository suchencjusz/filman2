"""Not yet released titles are recognised and kept out of proposals."""

from datetime import date

import pytest

from filman_crawler.tasks import utils
from filman_discord.utils import watchlist_pick_logic as pick
from filman_reports.seans_service import build_seans_data
from filman_server.database.release import is_unreleased

TODAY = date(2026, 12, 19)


@pytest.mark.parametrize(
    ("release_date", "year", "votes", "expected"),
    [
        ("2027-12-17", 2027, 0, True),
        ("2026-12-18", 2026, 0, False),  # the date wins over the missing votes
        ("2026-12-25", 2026, 40, True),
        (None, 2027, 0, True),
        (None, 2026, 0, True),
        (None, 2026, 120, False),
        (None, None, 0, True),
        (None, 2019, 0, False),
        (None, None, None, False),  # nothing scraped yet: do not hide it
    ],
)
def test_is_unreleased(release_date, year, votes, expected):
    assert is_unreleased(release_date, year, votes, TODAY) is expected


class _Fetcher:
    def __init__(self, page):
        self.page = page

    def fetch(self, url):
        return self.page


def test_release_date_prefers_the_polish_premiere():
    page = 'releaseWorldString:"2027-06-30", releaseCountryPublicString:"2027-07-02",'

    assert utils._fetch_release_date(_Fetcher(page), 1, "film") == date(2027, 7, 2)


def test_series_fall_back_to_the_world_premiere():
    assert utils._fetch_release_date(_Fetcher('releaseWorldString:"2010-12-05"'), 1, "serial") == date(2010, 12, 5)
    assert utils._fetch_release_date(_Fetcher(None), 1, "serial") is None


class _MetadataFetcher:
    """Answers the API with minimal metadata and records the page requests."""

    def __init__(self):
        self.pages = 0

    def fetch(self, url):
        if url.endswith("/info"):
            return '{"title": "X", "year": 2999}'
        if "/api/" in url:
            return "{}"
        self.pages += 1
        return 'releaseWorldString:"2999-02-02"'


@pytest.mark.parametrize(
    ("known", "pages", "stored"),
    [
        (None, 1, date(2999, 2, 2)),
        (date(2999, 1, 1), 1, date(2999, 2, 2)),  # postponed: read again
        (date(2000, 1, 1), 0, date(2000, 1, 1)),  # already premiered: no page request
    ],
)
def test_title_page_is_requested_only_while_the_premiere_can_change(known, pages, stored):
    fetcher = _MetadataFetcher()

    media = utils.fetch_media_details(fetcher, 1, "film", known_release_date=known)

    assert (fetcher.pages, media.release_date) == (pages, stored)


def test_missing_date_on_the_page_is_logged(caplog):
    assert utils._fetch_release_date(_Fetcher("<html>new layout</html>"), 7, "film") is None

    assert "No premiere date" in caplog.text


def _watchlist():
    return {
        "watchlist": [
            {"id": 1, "media_type": "film", "title": "Out", "year": 2020, "community_votes": 10},
            {"id": 2, "media_type": "film", "title": "Later", "year": 2999, "release_date": "2999-01-01"},
        ]
    }


def test_seans_marks_and_pick_skips_unreleased():
    data = build_seans_data({"test_user_a": _watchlist()})
    assert {c["title"]: c["unreleased"] for c in data["candidates"]} == {"Out": False, "Later": True}

    participant = pick.watchlist_from_export(_watchlist(), "test_user_a")
    assert [c.title for c in pick.pick_candidates([participant])] == ["Out"]
