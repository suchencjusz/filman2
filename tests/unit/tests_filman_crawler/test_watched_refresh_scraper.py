import datetime
import json

import pytest

from filman_crawler.main import do_task
from filman_crawler.tasks.refresh_user_watched import Scraper
from filman_crawler.tasks.utils import FilmWebRateLimiter
from filman_server.database.schemas import Task, TaskStatus, TaskTypes


class _FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = {}
        self.text = json.dumps(payload) if payload is not None else ""

    def json(self):
        return self._payload


class _FakeSession:
    """Minimal requests.Session double that records every call."""

    def __init__(self, handler):
        self._handler = handler
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method.upper(), "url": url, "kwargs": kwargs})
        return self._handler(method.upper(), url, kwargs)

    def urls(self):
        return [call["url"] for call in self.calls]


@pytest.fixture(autouse=True)
def _force_offline_rate_limit(monkeypatch):
    """Keep the filmweb pacing semantics but without real sleeping in tests."""
    limiter = FilmWebRateLimiter(min_interval=0.0, sleep=lambda _seconds: None)
    monkeypatch.setattr("filman_crawler.tasks.utils._filmweb_rate_limiter", limiter)
    monkeypatch.setattr("filman_crawler.tasks.utils._filmweb_user_id_cache", {})


def _make_task(task_type: TaskTypes = TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES, task_id: int = 7) -> Task:
    return Task(
        task_id=task_id,
        task_status=TaskStatus.RUNNING,
        task_type=task_type,
        task_job="fw_user",
        task_created=datetime.datetime(2026, 1, 1, 12, 0, 0),
    )


def _server_handler(method, url, kwargs):
    if url.endswith("/filmweb/user/watched/stale"):
        media_type = kwargs["params"]["media_type"]
        if kwargs["params"].get("never_refreshed"):
            return _FakeResponse(200, [])  # no backlog from a full sync
        assert kwargs["params"]["limit"] == 20
        return _FakeResponse(200, [10, 20, 30] if media_type == "film" else [201])
    if "/filmweb/watched/fw_user/30" in url:
        return _FakeResponse(200, {"date": "2020-05-01T18:30:00", "rate": 1, "comment": "stary"})
    if url.endswith("/filmweb/watched") and method == "POST":
        return _FakeResponse(200, {"ok": True})
    if "/tasks/update/status/" in url:
        return _FakeResponse(200, {"ok": True})
    if url.endswith("/tasks/create"):
        return _FakeResponse(200, {"ok": True})
    raise AssertionError(f"Unexpected server request: {method} {url}")


def _filmweb_handler(method, url, kwargs):
    if url.endswith("/api/v1/users/fw_user/id"):
        return _FakeResponse(200, {"userId": 555})
    if url.endswith("/votes/film/10"):
        return _FakeResponse(
            200,
            {
                "timestamp": 1700000000000,
                "rate": 8,
                "comment": "Nowy komentarz",
                "favorite": True,
                "seenInCinema": True,
            },
        )
    if url.endswith("/votes/film/20"):
        return _FakeResponse(404, None)
    if url.endswith("/votes/film/30"):
        # No timestamp on purpose -> the stored date must be preserved
        return _FakeResponse(200, {"rate": 5, "comment": None, "favorite": False, "seenInCinema": False})
    if url.endswith("/votes/serial/201"):
        return _FakeResponse(200, {"timestamp": 1700000000000, "rate": 6, "comment": "Serial"})
    raise AssertionError(f"Unexpected filmweb request: {method} {url}")


def test_refresh_updates_entries_skips_404_and_never_notifies_discord(caplog):
    filmweb_session = _FakeSession(_filmweb_handler)
    server_session = _FakeSession(_server_handler)

    scraper = Scraper(
        headers={},
        endpoint_url="http://filman_server:8000",
        session=filmweb_session,
        server_session=server_session,
        media_type="film",
    )

    assert scraper.scrap(_make_task()) is True

    # Silent refresh: no Discord notification task (or any other task) was queued
    assert [call for call in server_session.calls if call["url"].endswith("/tasks/create")] == []

    posts = [
        call
        for call in server_session.calls
        if call["method"] == "POST" and call["url"].endswith("/filmweb/watched")
    ]
    payloads = {post["kwargs"]["json"]["id_media"]: post["kwargs"]["json"] for post in posts}

    # media 20 returned 404 -> skipped, the rest is refreshed
    assert set(payloads) == {10, 30}

    assert payloads[10]["rate"] == 8
    assert payloads[10]["comment"] == "Nowy komentarz"
    assert payloads[10]["favorite"] is True
    assert payloads[10]["seen_in_cinema"] is True
    assert payloads[10]["media_type"] == "film"

    # comment cleared to None and the previous watch date preserved
    assert payloads[30]["comment"] is None
    assert payloads[30]["rate"] == 5
    assert payloads[30]["date"] == "2020-05-01T18:30:00"

    assert any("no longer exists" in record.message for record in caplog.records)

    status_calls = [call for call in server_session.calls if "/tasks/update/status/" in call["url"]]
    assert status_calls[-1]["url"].endswith("/tasks/update/status/7/completed")


def test_refresh_series_uses_serial_endpoints():
    filmweb_session = _FakeSession(_filmweb_handler)
    server_session = _FakeSession(_server_handler)

    scraper = Scraper(
        headers={},
        endpoint_url="http://filman_server:8000",
        session=filmweb_session,
        server_session=server_session,
        media_type="serial",
    )

    assert scraper.scrap(_make_task(TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES)) is True

    assert any("/votes/serial/201" in url for url in filmweb_session.urls())
    posts = [
        call
        for call in server_session.calls
        if call["method"] == "POST" and call["url"].endswith("/filmweb/watched")
    ]
    assert [post["kwargs"]["json"]["media_type"] for post in posts] == ["serial"]


def test_refresh_fails_when_stale_batch_cannot_be_fetched():
    def failing_server(method, url, kwargs):
        if url.endswith("/filmweb/user/watched/stale"):
            return _FakeResponse(500, {"detail": "boom"})
        raise AssertionError(f"Unexpected server request: {method} {url}")

    server_session = _FakeSession(failing_server)
    scraper = Scraper(
        headers={},
        endpoint_url="http://filman_server:8000",
        session=_FakeSession(_filmweb_handler),
        server_session=server_session,
        media_type="film",
    )

    assert scraper.scrap(_make_task()) is False
    assert [call for call in server_session.calls if call["method"] == "POST"] == []


def test_refresh_with_empty_batch_skips_filmweb_requests():
    def empty_server(method, url, kwargs):
        if url.endswith("/filmweb/user/watched/stale"):
            return _FakeResponse(200, [])
        if "/tasks/update/status/" in url:
            return _FakeResponse(200, {"ok": True})
        raise AssertionError(f"Unexpected server request: {method} {url}")

    filmweb_session = _FakeSession(lambda method, url, kwargs: (_ for _ in ()).throw(AssertionError(url)))
    server_session = _FakeSession(empty_server)

    scraper = Scraper(
        headers={},
        endpoint_url="http://filman_server:8000",
        session=filmweb_session,
        server_session=server_session,
        media_type="film",
    )

    assert scraper.scrap(_make_task(task_id=11)) is True
    assert filmweb_session.calls == []
    assert [call for call in server_session.calls if call["method"] == "POST"] == []
    assert server_session.urls()[-1].endswith("/tasks/update/status/11/completed")


def test_do_task_dispatches_refresh_tasks_with_media_type(monkeypatch):
    created = {}

    class _FakeScraper:
        def __init__(self, **kwargs):
            created.update(kwargs)

        def scrap(self, task):
            created["task_type"] = task.task_type
            return True

    monkeypatch.setattr("filman_crawler.main.user_watched_refresh_scrapper", _FakeScraper)
    monkeypatch.setattr(
        "filman_crawler.main._get_worker_sessions",
        lambda: (_FakeSession(_server_handler), _FakeSession(_filmweb_handler)),
    )

    do_task(_make_task(TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES, task_id=9))

    assert created["media_type"] == "serial"
    assert created["task_type"] == TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES


def _backlog_server(backlog, regular, created):
    def handler(method, url, kwargs):
        if url.endswith("/filmweb/user/watched/stale"):
            params = kwargs["params"]
            if params.get("never_refreshed"):
                assert params["limit"] == 50
                return _FakeResponse(200, backlog)
            return _FakeResponse(200, regular[: params["limit"]])
        if url.endswith("/filmweb/watched") and method == "POST":
            return _FakeResponse(200, {"ok": True})
        if "/tasks/update/status/" in url:
            return _FakeResponse(200, {"ok": True})
        if url.endswith("/tasks/create"):
            created.append(kwargs["json"])
            return _FakeResponse(200, {"ok": True})
        raise AssertionError(f"Unexpected server request: {method} {url}")

    return handler


def _vote_handler(failing=()):
    def handler(method, url, kwargs):
        if url.endswith("/api/v1/users/fw_user/id"):
            return _FakeResponse(200, {"userId": 555})
        media_id = int(url.rsplit("/", 1)[-1])
        if media_id in failing:
            return _FakeResponse(404, None)
        return _FakeResponse(200, {"timestamp": 1700000000000, "rate": 7})

    return handler


def _refreshed_ids(server_session):
    return [
        call["kwargs"]["json"]["id_media"]
        for call in server_session.calls
        if call["method"] == "POST" and call["url"].endswith("/filmweb/watched")
    ]


def test_full_backlog_batch_queues_continuation_after_completing():
    backlog = list(range(1000, 1050))
    created = []
    server_session = _FakeSession(_backlog_server(backlog, backlog, created))
    scraper = Scraper(
        headers={},
        endpoint_url="http://filman_server:8000",
        session=_FakeSession(_vote_handler()),
        server_session=server_session,
        media_type="film",
    )

    assert scraper.scrap(_make_task(task_id=21)) is True

    assert _refreshed_ids(server_session) == backlog
    # Regular rotation is skipped while a full backlog batch is processed.
    stale_calls = [c for c in server_session.calls if c["url"].endswith("/watched/stale")]
    assert len(stale_calls) == 1
    # The task is completed before its continuation is queued (dedup of active tasks).
    urls = server_session.urls()
    assert urls.index("http://filman_server:8000/tasks/update/status/21/completed") < urls.index(
        "http://filman_server:8000/tasks/create"
    )
    assert [(c["task_type"], c["task_job"]) for c in created] == [
        ("refresh_filmweb_user_watched_movies", "fw_user")
    ]


def test_small_backlog_is_combined_with_regular_rotation_without_continuation():
    created = []
    backlog = [1, 2]
    regular = [1, 2, 3, 4]  # never refreshed rows sort first in the rotation
    server_session = _FakeSession(_backlog_server(backlog, regular, created))
    scraper = Scraper(
        headers={},
        endpoint_url="http://filman_server:8000",
        session=_FakeSession(_vote_handler()),
        server_session=server_session,
        media_type="film",
    )

    assert scraper.scrap(_make_task()) is True

    assert _refreshed_ids(server_session) == [1, 2, 3, 4]
    assert created == []


def test_backlog_that_keeps_failing_does_not_loop():
    backlog = list(range(2000, 2050))
    created = []
    server_session = _FakeSession(_backlog_server(backlog, backlog, created))
    scraper = Scraper(
        headers={},
        endpoint_url="http://filman_server:8000",
        session=_FakeSession(_vote_handler(failing=set(backlog))),
        server_session=server_session,
        media_type="serial",
    )

    assert scraper.scrap(_make_task(TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES)) is True
    assert _refreshed_ids(server_session) == []
    assert created == []
