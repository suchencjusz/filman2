import asyncio

import pytest

from filman_discord.utils.local_api import _watchlist_rows_to_export, fetch_local_mappings, fetch_user_export
from filman_discord.utils.watchlist_pick_logic import WatchlistPickError


class _Response:
    def __init__(self, status, payload=None):
        self.status = status
        self.ok = 200 <= status < 300
        self._payload = payload

    async def json(self):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    """Minimal aiohttp.ClientSession stand-in: maps a URL suffix to a response."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def get(self, url, params=None):
        self.calls.append((url, params))
        for suffix, response in self.routes.items():
            if url.endswith(suffix):
                return response
        raise AssertionError(f"unexpected request {url}")


def run(coro):
    return asyncio.run(coro)


def test_mappings_returned_as_list():
    session = _Session({"/filmweb/user/mappings": _Response(200, [{"filmweb_id": "a", "discord_id": 1}])})
    assert run(fetch_local_mappings(session)) == [{"filmweb_id": "a", "discord_id": 1}]


def test_mappings_non_list_payload_becomes_empty():
    assert run(fetch_local_mappings(_Session({"/filmweb/user/mappings": _Response(200, {"x": 1})}))) == []


def test_mappings_http_error_is_user_facing():
    with pytest.raises(WatchlistPickError, match="HTTP 500"):
        run(fetch_local_mappings(_Session({"/filmweb/user/mappings": _Response(500)})))


def test_mappings_without_a_session_is_user_facing():
    with pytest.raises(WatchlistPickError):
        run(fetch_local_mappings(None))


def test_export_is_requested_by_discord_id_when_known():
    session = _Session({"/filmweb/user/watched/export": _Response(200, {"movies": [1], "watchlist": []})})
    result = run(fetch_user_export(session, {"filmweb_id": "test_user_a", "discord_id": 42}))
    assert result == {"movies": [1], "watchlist": []}
    assert session.calls == [("http://filman_server:8000/filmweb/user/watched/export", {"discord_id": 42})]


def test_export_falls_back_to_filmweb_id_without_discord_id():
    session = _Session({"/filmweb/user/watched/export": _Response(200, {})})
    run(fetch_user_export(session, {"filmweb_id": "test_user_a", "discord_id": None}))
    assert session.calls[0][1] == {"filmweb_id": "test_user_a"}


def test_user_without_watched_titles_still_gets_their_watchlist():
    rows = [
        {
            "id_media": 10,
            "priority": 2,
            "date": "2026-01-02T00:00:00",
            "media": {"id": 10, "title": "Tytuł", "media_type": "film", "tags": []},
        },
        "garbage",
    ]
    session = _Session(
        {
            "/filmweb/user/watched/export": _Response(404),
            "/filmweb/watchlist/test_user_a": _Response(200, rows),
        }
    )
    result = run(fetch_user_export(session, {"filmweb_id": "test_user_a", "discord_id": 1}))
    assert result["movies"] == [] and result["series"] == []
    assert result["watchlist"] == [
        {"id": 10, "title": "Tytuł", "media_type": "film", "tags": [], "priority": 2, "date": "2026-01-02T00:00:00"}
    ]


def test_user_with_nothing_at_all_gets_an_empty_export():
    session = _Session(
        {"/filmweb/user/watched/export": _Response(404), "/filmweb/watchlist/test_user_a": _Response(404)}
    )
    assert run(fetch_user_export(session, {"filmweb_id": "test_user_a", "discord_id": 1})) == {
        "movies": [],
        "series": [],
        "watchlist": [],
    }


def test_export_server_error_is_user_facing():
    session = _Session({"/filmweb/user/watched/export": _Response(500)})
    with pytest.raises(WatchlistPickError, match="test_user_a.*500"):
        run(fetch_user_export(session, {"filmweb_id": "test_user_a", "discord_id": 1}))


def test_watchlist_rows_without_media_keep_the_row_id():
    result = _watchlist_rows_to_export([{"id_media": 3, "priority": 1}])
    assert result["watchlist"] == [{"id": 3, "priority": 1, "date": None}]
