import datetime
import json
from unittest.mock import MagicMock

import requests

from filman_crawler.main import check_there_are_any_tasks, do_task, get_task_to_do
from filman_crawler.tasks.scrap_movie import Scraper as MovieScraper
from filman_crawler.tasks.utils import (
    DEFAULT_TIMEOUT,
    SERVER_HEADERS,
    FilmWeb,
    Tasks,
    Updaters,
    extract_watchlist_media_ids,
    fetch_media_details,
)
from filman_server.database.schemas import (
    FilmWebMediaCreate,
    FilmWebUserWatchedCreate,
    Task,
    TaskStatus,
    TaskTypes,
)


def test_tasks_client_uses_timeout_and_server_headers():
    mock_session = MagicMock(spec=requests.Session)
    mock_response = MagicMock(status_code=200)
    mock_session.request.return_value = mock_response

    tasks_client = Tasks(
        headers={"Host": "www.filmweb.pl", "User-Agent": "ua"},
        endpoint_url="http://filman_server:8000",
        session=mock_session,
    )

    assert tasks_client.update_task_status(42, TaskStatus.COMPLETED) is True
    mock_session.request.assert_called_once_with(
        "GET",
        "http://filman_server:8000/tasks/update/status/42/completed",
        timeout=DEFAULT_TIMEOUT,
        headers=SERVER_HEADERS,
    )


def test_tasks_client_handles_request_exception():
    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.side_effect = requests.exceptions.Timeout("timed out")

    tasks_client = Tasks(
        headers={"Host": "www.filmweb.pl"},
        endpoint_url="http://filman_server:8000",
        session=mock_session,
    )

    assert tasks_client.update_task_status(42, TaskStatus.ERROR) is False


def test_check_there_are_any_tasks_passes_timeout(monkeypatch):
    mock_session = MagicMock(spec=requests.Session)
    mock_session.head.return_value = MagicMock(status_code=200)
    monkeypatch.setattr("filman_crawler.main._server_session", mock_session)

    assert check_there_are_any_tasks() is True
    assert mock_session.head.call_args.kwargs["timeout"] == DEFAULT_TIMEOUT
    assert mock_session.head.call_args.kwargs["headers"] == SERVER_HEADERS


def test_get_task_to_do_handles_404_and_connection_error(monkeypatch):
    mock_session = MagicMock(spec=requests.Session)
    mock_session.get.return_value = MagicMock(status_code=404)
    monkeypatch.setattr("filman_crawler.main._server_session", mock_session)

    task, reachable = get_task_to_do()
    assert task is None
    assert reachable is True

    mock_session.get.side_effect = requests.exceptions.ConnectionError("refused")
    task, reachable = get_task_to_do()
    assert task is None
    assert reachable is False


def test_do_task_marks_error_when_scraper_raises(monkeypatch):
    mock_tasks_instance = MagicMock()
    monkeypatch.setattr("filman_crawler.main.Tasks", MagicMock(return_value=mock_tasks_instance))

    mock_scraper = MagicMock()
    mock_scraper.scrap.side_effect = RuntimeError("boom")
    monkeypatch.setattr("filman_crawler.main.movie_scrapper", MagicMock(return_value=mock_scraper))

    task = Task(
        task_id=7,
        task_status=TaskStatus.RUNNING,
        task_type=TaskTypes.SCRAP_FILMWEB_MOVIE,
        task_job="628",
        task_created=datetime.datetime.now(),
    )

    do_task(task)
    mock_tasks_instance.update_task_status.assert_called_once_with(7, TaskStatus.ERROR)


def test_movie_scraper_returns_false_on_invalid_json(monkeypatch):
    scraper = MovieScraper(headers={}, endpoint_url="http://filman_server:8000", movie_id="628")
    monkeypatch.setattr(FilmWeb, "has_fresh_metadata", lambda self, media_id: False)
    monkeypatch.setattr(scraper, "fetch", lambda url: "not-json")

    task = Task(
        task_id=1,
        task_status=TaskStatus.RUNNING,
        task_type=TaskTypes.SCRAP_FILMWEB_MOVIE,
        task_job="628",
        task_created=datetime.datetime.now(),
    )

    assert scraper.scrap(task) is False


def test_filmweb_client_posts_unified_media_and_watched():
    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.return_value = MagicMock(status_code=200)

    client = FilmWeb(
        headers={"User-Agent": "ua"},
        endpoint_url="http://filman_server:8000",
        session=mock_session,
    )

    media = FilmWebMediaCreate(id=628, media_type="film", title="Matrix", year=1999)
    assert client.update_media(media) is True
    assert mock_session.request.call_args[0][:2] == ("POST", "http://filman_server:8000/filmweb/media")

    watched = FilmWebUserWatchedCreate(
        id_media=628,
        filmweb_id="user1",
        media_type="film",
        date=datetime.datetime(2024, 1, 1, 12, 0, 0),
        rate=8,
        favorite=True,
    )
    assert client.add_watched(watched) is True
    assert mock_session.request.call_args[0][:2] == ("POST", "http://filman_server:8000/filmweb/watched")


def test_external_request_is_rate_limited_and_retries_429(monkeypatch):
    limiter = MagicMock()
    monkeypatch.setattr("filman_crawler.tasks.utils._filmweb_rate_limiter", limiter)

    mock_session = MagicMock(spec=requests.Session)
    mock_session.request.side_effect = [
        MagicMock(status_code=429, headers={"Retry-After": "20"}),
        MagicMock(status_code=200),
    ]

    updater = Updaters(
        headers={"User-Agent": "ua"},
        endpoint_url="http://filman_server:8000",
        session=mock_session,
    )
    response = updater._request("GET", "https://www.filmweb.pl/api/v1/title/628/info")

    assert response.status_code == 200
    assert mock_session.request.call_count == 2
    assert limiter.wait.call_count == 2
    limiter.impose_cooldown.assert_called_once_with(20.0)


def test_fetch_media_details_builds_full_metadata():
    payloads = {
        "https://www.filmweb.pl/api/v1/title/628/info": {
            "title": "Matrix",
            "originalTitle": "The Matrix",
            "year": 1999,
            "subType": "film",
            "posterPath": "/poster.jpg",
        },
        "https://www.filmweb.pl/api/v1/film/628/rating": {
            "rate": 8.1,
            "count": 1000,
            "countWantToSee": 20,
            "countVote1": 1,
            "countVote10": 500,
        },
        "https://www.filmweb.pl/api/v1/film/628/preview": {
            "duration": 136,
            "siteRecommends": True,
            "plotOrDescriptionSynopsis": "Synopsis",
            "internationalTitle": {"title": "The Matrix"},
            "coverPhoto": {"photo": {"sourcePath": "/cover.jpg"}},
            "directors": [{"id": 1, "name": "Lana Wachowski"}],
            "mainCast": [{"id": 2, "name": "Keanu Reeves"}],
            "genres": [{"id": 3, "name": {"text": "Sci-Fi"}}],
            "countries": [{"id": 4, "code": "PL"}],
        },
        "https://www.filmweb.pl/api/v1/film/628/critics/rating": {
            "rate": 7.5,
            "count": 50,
        },
    }

    fetcher = MagicMock()
    fetcher.fetch.side_effect = lambda url: json.dumps(payloads[url]) if url in payloads else None

    media = fetch_media_details(fetcher, 628, "film")

    assert media is not None
    assert media.title == "Matrix"
    assert media.original_title == "The Matrix"
    assert media.year == 1999
    assert media.duration == 136
    assert media.community_rate == 8.1
    assert media.critics_rate is None
    assert media.critics_votes is None
    assert fetcher.fetch.call_count == 3
    assert all("critics/rating" not in call.args[0] for call in fetcher.fetch.call_args_list)
    assert media.votes_distribution == {"1": 1, "10": 500}
    assert media.metadata_updated_at is not None
    assert {(tag.type, tag.name) for tag in media.tags} == {
        ("director", "Lana Wachowski"),
        ("actor", "Keanu Reeves"),
        ("genre", "Sci-Fi"),
        ("country", "PL"),
    }


def test_extract_watchlist_media_ids_handles_nested_payloads():
    assert extract_watchlist_media_ids({"want2see": [{"id": 1}, {"id": {"id": 2}}, 3]}) == [1, 2, 3]
