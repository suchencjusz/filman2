import datetime
import json
import logging
import threading
from unittest.mock import MagicMock

import pytest
import requests

from filman_crawler import main
from filman_crawler.tasks import utils
from filman_crawler.tasks.scrap_movie import Scraper as MovieScraper
from filman_crawler.tasks.scrap_series import Scraper as SeriesScraper
from filman_crawler.tasks.scrap_user_watched_movies import Scraper as WatchedMoviesScraper
from filman_crawler.tasks.scrap_user_watched_series import Scraper as WatchedSeriesScraper
from filman_server.database.schemas import FilmWebUserWatchedCreate, Task, TaskStatus, TaskTypes


def _task(task_type=TaskTypes.SCRAP_FILMWEB_MOVIE):
    return Task(
        task_id=7,
        task_status=TaskStatus.RUNNING,
        task_type=task_type,
        task_job="628",
        task_created=datetime.datetime.now(),
    )


def test_rate_limiter_spaces_requests_and_applies_minimum_cooldown():
    now = [0.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    limiter = utils.FilmWebRateLimiter(
        sleep=sleep,
        monotonic=lambda: now[0],
        random_uniform=lambda _min, _max: 1.1,
    )
    limiter.wait()
    limiter.wait()
    limiter.impose_cooldown(3)
    limiter.wait()

    assert sleeps == pytest.approx([1.1, 10.0])


def test_server_outage_errors_are_rate_limited(monkeypatch, caplog):
    # Driven by a fake clock: the real time.monotonic() counts from boot, so which branch
    # ran used to depend on how long the CI machine had been up.
    now = [1000.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(main, "_last_outage_error_log", 0.0)

    with caplog.at_level(logging.WARNING):
        main._log_server_connection_error("down 1")
        now[0] += main.OUTAGE_ERROR_LOG_INTERVAL_SECONDS - 1
        main._log_server_connection_error("down 2")
        now[0] += 1
        main._log_server_connection_error("down 3")

    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.ERROR, "down 1"),
        (logging.WARNING, "down 2"),
        (logging.ERROR, "down 3"),
    ]


def test_filmweb_user_id_cache_expires_after_one_hour(monkeypatch):
    limiter = MagicMock()
    monkeypatch.setattr(utils, "_filmweb_rate_limiter", limiter)
    with utils._filmweb_user_id_cache_lock:
        utils._filmweb_user_id_cache.clear()

    now = [100.0]
    monkeypatch.setattr(utils.time, "monotonic", lambda: now[0])
    session = MagicMock(spec=requests.Session)
    session.request.return_value = MagicMock(status_code=200)
    session.request.return_value.json.return_value = {"userId": 123}

    assert utils.fetch_filmweb_user_id("cache-user", {}, session=session) == 123
    now[0] += 3599
    assert utils.fetch_filmweb_user_id("cache-user", {}, session=session) == 123
    assert session.request.call_count == 1

    now[0] += 1
    assert utils.fetch_filmweb_user_id("cache-user", {}, session=session) == 123
    assert session.request.call_count == 2
    assert limiter.wait.call_count == 2


def test_metadata_freshness_accepts_iso_dates_and_seven_day_boundary():
    now = datetime.datetime(2026, 11, 29, 12, 0, 0)
    assert utils.is_metadata_fresh(now - datetime.timedelta(days=7), now=now)
    assert not utils.is_metadata_fresh(now - datetime.timedelta(days=7, microseconds=1), now=now)
    assert utils.is_metadata_fresh("2026-11-29T11:00:00Z", now=now)
    assert not utils.is_metadata_fresh(None, now=now)


@pytest.mark.parametrize(
    ("scraper_class", "module", "task_type"),
    [
        (MovieScraper, "filman_crawler.tasks.scrap_movie", TaskTypes.SCRAP_FILMWEB_MOVIE),
        (SeriesScraper, "filman_crawler.tasks.scrap_series", TaskTypes.SCRAP_FILMWEB_SERIES),
    ],
)
def test_fresh_media_completes_task_without_filmweb(monkeypatch, scraper_class, module, task_type):
    filmweb = MagicMock()
    filmweb.has_fresh_metadata.return_value = True
    tasks = MagicMock()
    tasks.update_task_status.return_value = True
    monkeypatch.setattr(f"{module}.FilmWeb", MagicMock(return_value=filmweb))
    monkeypatch.setattr(f"{module}.Tasks", MagicMock(return_value=tasks))

    scraper = scraper_class(headers={}, endpoint_url="http://server")
    scraper.fetch = MagicMock()
    assert scraper.scrap(_task(task_type)) is True
    scraper.fetch.assert_not_called()
    tasks.update_task_status.assert_called_once_with(7, TaskStatus.COMPLETED)


def _serial_payloads(include_episode_count=True):
    return {
        "https://www.filmweb.pl/api/v1/title/628/info": {"title": "Serial", "year": 2024},
        "https://www.filmweb.pl/api/v1/film/628/rating": {"rate": 8.0},
        "https://www.filmweb.pl/api/v1/film/628/preview": {
            "duration": 50,
            "plotOrDescriptionSynopsis": "Opis",
        },
        "https://www.filmweb.pl/api/v1/film/628/counters": {
            "seasons_count": 2,
            **({"episodes_count": 12} if include_episode_count else {}),
        },
        "https://www.filmweb.pl/api/v1/serial/628/seasons": {"seasons": [{"season": 1}, {"season": 2}]},
        "https://www.filmweb.pl/api/v1/serial/628/season/1/episodes": {
            "episodes": [{"duration": 20}, {"duration": 30}]
        },
        "https://www.filmweb.pl/api/v1/serial/628/season/2/episodes": {"episodes": [{"duration": 40}]},
    }


def _fetch_serial(payloads):
    fetcher = MagicMock()
    fetcher.fetch.side_effect = lambda url: json.dumps(payloads[url]) if url in payloads else None
    media = utils.fetch_media_details(fetcher, 628, "serial")
    return media, fetcher


def test_serial_uses_preview_duration_times_episode_count():
    media, fetcher = _fetch_serial(_serial_payloads())
    assert media.duration == 600
    assert fetcher.fetch.call_count == 5
    assert all("/season" not in call.args[0] for call in fetcher.fetch.call_args_list)


def test_serial_falls_back_to_season_episodes():
    media, fetcher = _fetch_serial(_serial_payloads(include_episode_count=False))
    assert media.duration == 90
    urls = [call.args[0] for call in fetcher.fetch.call_args_list]
    assert "https://www.filmweb.pl/api/v1/serial/628/seasons" in urls
    assert sum(url.endswith("/episodes") for url in urls) == 2



@pytest.mark.parametrize(
    ("scraper_class", "module", "items_argument", "media_type"),
    [
        (
            WatchedMoviesScraper,
            "filman_crawler.tasks.scrap_user_watched_movies",
            "movies_watched",
            "film",
        ),
        (
            WatchedSeriesScraper,
            "filman_crawler.tasks.scrap_user_watched_series",
            "series_watched",
            "serial",
        ),
    ],
)
def test_watched_scraper_does_not_queue_fresh_metadata(
    monkeypatch, scraper_class, module, items_argument, media_type
):
    filmweb = MagicMock()
    filmweb.add_watched.return_value = True
    filmweb.has_fresh_metadata.return_value = True
    tasks = MagicMock()
    tasks.update_task_status.return_value = True
    monkeypatch.setattr(f"{module}.FilmWeb", MagicMock(return_value=filmweb))
    monkeypatch.setattr(f"{module}.Tasks", MagicMock(return_value=tasks))

    scraper = scraper_class(headers={}, endpoint_url="http://server")
    scraper.fetch = MagicMock()
    watched = FilmWebUserWatchedCreate(id_media=628, filmweb_id="user", media_type=media_type)
    kwargs = {
        "filmweb_id": "user",
        "filmweb_user_id": 123,
        items_argument: [watched],
        "first_time_scrap": True,
        "task_id": 7,
    }

    assert scraper.update_data(**kwargs) is True
    tasks.create_task.assert_not_called()
    tasks.update_task_status.assert_called_once_with(7, TaskStatus.COMPLETED)
    # Storing votes makes no Filmweb request (the watchlist has its own task).
    scraper.fetch.assert_not_called()


WATCHED_SCRAPERS_ARGNAMES = (
    "scraper_class",
    "module",
    "items_argument",
    "media_type",
    "notification_media_type",
    "scrap_task_type",
)

WATCHED_SCRAPERS = [
    (
        WatchedMoviesScraper,
        "filman_crawler.tasks.scrap_user_watched_movies",
        "movies_watched",
        "film",
        "movie",
        TaskTypes.SCRAP_FILMWEB_MOVIE,
    ),
    (
        WatchedSeriesScraper,
        "filman_crawler.tasks.scrap_user_watched_series",
        "series_watched",
        "serial",
        "series",
        TaskTypes.SCRAP_FILMWEB_SERIES,
    ),
]


def _watched_scraper(
    monkeypatch,
    scraper_class,
    module,
    *,
    add_watched=True,
    fresh_metadata=False,
    notification_sent=True,
):
    filmweb = MagicMock()
    filmweb.add_watched.return_value = add_watched
    filmweb.has_fresh_metadata.return_value = fresh_metadata
    tasks = MagicMock()
    tasks.update_task_status.return_value = True
    notifications = MagicMock()
    notifications.send_notification.return_value = notification_sent
    monkeypatch.setattr(f"{module}.FilmWeb", MagicMock(return_value=filmweb))
    monkeypatch.setattr(f"{module}.Tasks", MagicMock(return_value=tasks))
    monkeypatch.setattr(f"{module}.DiscordNotifications", MagicMock(return_value=notifications))

    scraper = scraper_class(headers={}, endpoint_url="http://server")
    return scraper, filmweb, tasks, notifications


@pytest.mark.parametrize(
    WATCHED_SCRAPERS_ARGNAMES,
    WATCHED_SCRAPERS,
)
def test_watched_scraper_queues_scrap_and_notification_matrix(
    monkeypatch,
    scraper_class,
    module,
    items_argument,
    media_type,
    notification_media_type,
    scrap_task_type,
):
    scraper, filmweb, tasks, notifications = _watched_scraper(monkeypatch, scraper_class, module)
    watched = FilmWebUserWatchedCreate(id_media=628, filmweb_id="user", media_type=media_type)
    kwargs = {
        "filmweb_id": "user",
        "filmweb_user_id": 123,
        "first_time_scrap": False,
        "task_id": 7,
        items_argument: [watched],
    }

    # stale metadata + incremental scrap -> media scrap task and notification
    assert scraper.update_data(**kwargs) is True
    queued = tasks.create_task.call_args.args[0]
    assert queued.task_type == scrap_task_type
    assert queued.task_job == "628"
    assert queued.task_status == TaskStatus.QUEUED
    notifications.send_notification.assert_called_once_with(
        filmweb_id="user",
        media_type=notification_media_type,
        media_id=628,
    )

    # fresh metadata + incremental scrap -> notification only
    tasks.create_task.reset_mock()
    notifications.send_notification.reset_mock()
    filmweb.has_fresh_metadata.return_value = True
    assert scraper.update_data(**kwargs) is True
    tasks.create_task.assert_not_called()
    notifications.send_notification.assert_called_once()

    # stale metadata + first full scrap -> media scrap task only
    tasks.create_task.reset_mock()
    notifications.send_notification.reset_mock()
    filmweb.has_fresh_metadata.return_value = False
    assert scraper.update_data(**{**kwargs, "first_time_scrap": True}) is True
    tasks.create_task.assert_called_once()
    notifications.send_notification.assert_not_called()
    tasks.update_task_status.assert_called_with(7, TaskStatus.COMPLETED)


@pytest.mark.parametrize(
    WATCHED_SCRAPERS_ARGNAMES,
    WATCHED_SCRAPERS,
)
def test_watched_scraper_skips_queueing_when_watched_fails(
    monkeypatch,
    scraper_class,
    module,
    items_argument,
    media_type,
    notification_media_type,
    scrap_task_type,
):
    scraper, _, tasks, notifications = _watched_scraper(
        monkeypatch, scraper_class, module, add_watched=False
    )
    watched = FilmWebUserWatchedCreate(id_media=628, filmweb_id="user", media_type=media_type)

    assert (
        scraper.update_data(
            filmweb_id="user",
            filmweb_user_id=123,
            first_time_scrap=False,
            task_id=7,
            **{items_argument: [watched]},
        )
        is True
    )
    tasks.create_task.assert_not_called()
    notifications.send_notification.assert_not_called()
    tasks.update_task_status.assert_called_once_with(7, TaskStatus.COMPLETED)


@pytest.mark.parametrize(
    WATCHED_SCRAPERS_ARGNAMES,
    WATCHED_SCRAPERS,
)
def test_watched_scraper_survives_failing_notification(
    monkeypatch,
    scraper_class,
    module,
    items_argument,
    media_type,
    notification_media_type,
    scrap_task_type,
):
    scraper, _, tasks, notifications = _watched_scraper(
        monkeypatch, scraper_class, module, notification_sent=False
    )
    watched = FilmWebUserWatchedCreate(id_media=628, filmweb_id="user", media_type=media_type)

    assert (
        scraper.update_data(
            filmweb_id="user",
            filmweb_user_id=123,
            first_time_scrap=False,
            task_id=7,
            **{items_argument: [watched]},
        )
        is True
    )
    notifications.send_notification.assert_called_once()
    tasks.create_task.assert_called_once()
    tasks.update_task_status.assert_called_once_with(7, TaskStatus.COMPLETED)


def test_orphaned_task_recovery_requeues_all_running_tasks():
    session = MagicMock(spec=requests.Session)
    session.get.return_value = MagicMock(status_code=200)
    assert main.recover_orphaned_tasks(session) is True
    session.get.assert_called_once_with(
        f"{main.CORE_ENDPOINT}/tasks/update/stuck/0",
        headers=utils.SERVER_HEADERS,
        timeout=utils.DEFAULT_TIMEOUT,
    )


def test_worker_sessions_are_reused_per_thread_but_not_shared():
    first = main._get_worker_sessions()
    assert main._get_worker_sessions() == first

    other = []
    thread = threading.Thread(target=lambda: other.append(main._get_worker_sessions()))
    thread.start()
    thread.join()

    assert other[0][0] is not first[0]
    assert other[0][1] is not first[1]
