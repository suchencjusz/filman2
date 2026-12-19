import datetime
from unittest.mock import MagicMock

import pytest
import requests

from filman_crawler.main import do_task
from filman_crawler.tasks import sync_user_watched
from filman_crawler.tasks.filmweb_auth import FilmwebAuthError
from filman_crawler.tasks.sync_user_watched import Scraper
from filman_server.database.schemas import Task, TaskStatus, TaskTypes

SERVER = "http://filman_server:8000"
FAKE_USER_ID = 7654321
TS_MS = 1_700_000_000_000


def _task(task_type=TaskTypes.SYNC_FILMWEB_USER_WATCHED_MOVIES, job="test_user_a"):
    return Task(
        task_id=77,
        task_status=TaskStatus.RUNNING,
        task_type=task_type,
        task_job=job,
        task_created=datetime.datetime(2026, 1, 1),
    )


def _votes(ids):
    return [{"id": {"id": media_id, "name": "film"}, "timestamp": TS_MS} for media_id in ids]


def _server_session(sync_status=200):
    session = MagicMock(spec=requests.Session)

    def request(method, url, **kwargs):
        response = MagicMock(status_code=200)
        response.headers = {}
        if url.endswith("/filmweb/watched/sync"):
            response.status_code = sync_status
            response.json.return_value = {"created": 1, "updated": 0, "removed": 0, "total": 3}
        return response

    session.request.side_effect = request
    return session


def _sync_payload(session):
    calls = [c for c in session.request.call_args_list if c.args[1].endswith("/filmweb/watched/sync")]
    assert len(calls) == 1
    return calls[0].kwargs["json"]


def _status_updates(session):
    return [c.args[1] for c in session.request.call_args_list if "/tasks/update/status/" in c.args[1]]


@pytest.fixture
def fake_filmweb(monkeypatch):
    """Votes 1..3; rates: 1 -> 10, 2 -> 0 (seen, not rated), 3 has no rate filter hit."""
    state = {"total": 3, "all_votes": _votes([1, 2, 3]), "fail_all": False, "calls": []}

    def fake_fetch_all_votes(auth, user_id, entity, filters=None):
        state["calls"].append((entity, filters))
        if filters is None:
            if state["fail_all"]:
                return None
            return state["all_votes"], state["total"]
        rate = filters["rateStart"]
        by_rate = {10: [1], 0: [2]}
        return _votes(by_rate.get(rate, [])), len(by_rate.get(rate, []))

    monkeypatch.setattr(sync_user_watched, "fetch_all_votes", fake_fetch_all_votes)
    monkeypatch.setattr(sync_user_watched, "fetch_filmweb_user_id", lambda *a, **k: FAKE_USER_ID)
    return state


def _scraper(server_session, auth=None, media_type="film"):
    return Scraper(
        headers={"User-Agent": "ua"},
        endpoint_url=SERVER,
        session=MagicMock(spec=requests.Session),
        server_session=server_session,
        media_type=media_type,
        auth=auth or MagicMock(),
    )


def test_full_sync_sends_complete_history_with_rates(fake_filmweb):
    server = _server_session()

    assert _scraper(server).scrap(_task()) is True

    payload = _sync_payload(server)
    assert payload["filmweb_id"] == "test_user_a"
    assert payload["media_type"] == "film"
    assert payload["remove_missing"] is True
    expected_date = datetime.datetime.fromtimestamp(TS_MS / 1000).isoformat()
    assert payload["items"] == [
        {"id_media": 1, "date": expected_date, "rate": 10},
        {"id_media": 2, "date": expected_date, "rate": 0},
        {"id_media": 3, "date": expected_date, "rate": None},
    ]
    assert _status_updates(server) == [f"{SERVER}/tasks/update/status/77/completed"]
    # No Discord notifications or per-title vote requests.
    assert not any("/tasks/create" in c.args[1] for c in server.request.call_args_list)


def test_rate_filters_stop_once_every_title_is_rated(fake_filmweb):
    fake_filmweb["all_votes"] = _votes([1, 2])
    fake_filmweb["total"] = 2

    assert _scraper(_server_session()).scrap(_task()) is True

    rate_filters = [f["rateStart"] for _, f in fake_filmweb["calls"] if f]
    assert rate_filters == list(range(10, -1, -1))  # 10 found first, 0 found last
    fake_filmweb["calls"].clear()
    fake_filmweb["all_votes"] = _votes([1])
    fake_filmweb["total"] = 1
    assert _scraper(_server_session()).scrap(_task()) is True
    assert [f["rateStart"] for _, f in fake_filmweb["calls"] if f] == [10]


def test_incomplete_history_never_removes_titles(fake_filmweb):
    fake_filmweb["total"] = 500  # Filmweb reports more votes than were fetched
    server = _server_session()

    assert _scraper(server).scrap(_task()) is True
    assert _sync_payload(server)["remove_missing"] is False


def test_series_sync_uses_serial_entity(fake_filmweb):
    server = _server_session()
    assert _scraper(server, media_type="series").scrap(_task(TaskTypes.SYNC_FILMWEB_USER_WATCHED_SERIES)) is True
    assert {entity for entity, _ in fake_filmweb["calls"]} == {"serial"}
    assert _sync_payload(server)["media_type"] == "serial"


def test_without_filmweb_session_task_fails(monkeypatch, fake_filmweb):
    monkeypatch.setattr(sync_user_watched, "get_filmweb_auth", lambda *args, **kwargs: None)
    server = _server_session()
    scraper = Scraper(headers={}, endpoint_url=SERVER, server_session=server)

    assert scraper.scrap(_task()) is False
    assert server.request.call_count == 0


def test_failed_history_fetch_fails_task(fake_filmweb):
    fake_filmweb["fail_all"] = True
    server = _server_session()

    assert _scraper(server).scrap(_task()) is False
    assert _status_updates(server) == []


def test_expired_session_fails_task(monkeypatch, fake_filmweb):
    def expired(*args, **kwargs):
        raise FilmwebAuthError("session_expired", "Filmweb session expired")

    monkeypatch.setattr(sync_user_watched, "fetch_all_votes", expired)
    assert _scraper(_server_session()).scrap(_task()) is False


def test_server_rejecting_sync_fails_task(fake_filmweb):
    server = _server_session(sync_status=404)
    assert _scraper(server).scrap(_task()) is False
    assert _status_updates(server) == []


@pytest.mark.parametrize(
    "task_type, media_type",
    [
        (TaskTypes.SYNC_FILMWEB_USER_WATCHED_MOVIES, "film"),
        (TaskTypes.SYNC_FILMWEB_USER_WATCHED_SERIES, "serial"),
    ],
)
def test_do_task_dispatches_sync(monkeypatch, task_type, media_type):
    scraper = MagicMock()
    scraper.scrap.return_value = True
    factory = MagicMock(return_value=scraper)
    monkeypatch.setattr("filman_crawler.main.user_watched_sync_scrapper", factory)
    monkeypatch.setattr("filman_crawler.main.Tasks", MagicMock())

    do_task(_task(task_type))

    assert factory.call_args.kwargs["media_type"] == media_type
    scraper.scrap.assert_called_once()
