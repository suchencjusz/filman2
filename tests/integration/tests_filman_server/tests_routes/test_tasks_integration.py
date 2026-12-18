import logging
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from filman_server.database import models, schemas
from filman_server.database.db import Base, get_db
from filman_server.main import app

SQLALCHEMY_DATABASE_URL = "sqlite:///./test.db"  # memory db is not working for some reason
engine = create_engine(SQLALCHEMY_DATABASE_URL)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    try:
        db = TestingSessionLocal()
        yield db
    finally:
        db.close_all()


app.dependency_overrides[get_db] = override_get_db

models.Base.metadata.create_all(bind=engine)

client = TestClient(app)


@pytest.fixture(scope="module")
def test_client():
    yield client


@pytest.fixture(autouse=True)
def clear_database():
    engine = create_engine(SQLALCHEMY_DATABASE_URL)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


# Nomral task creation process
# /tasks/create
def test_create_task(test_client: TestClient):
    task_data = {
        "task_status": "queued",
        "task_type": "scrap_filmweb_user",
        "task_job": "sample_user",
        "task_created": "2021-01-01T00:00:00",
        "task_started": "2021-01-01T00:00:00",
        "task_finished": "2021-01-01T00:00:00",
    }

    response = test_client.post("/tasks/create", json=task_data)

    assert response.status_code == 200

    task = response.json()

    assert task["task_id"] is not None
    assert task["task_status"] == task_data["task_status"]
    assert task["task_type"] == task_data["task_type"]
    assert task["task_job"] == task_data["task_job"]
    assert task["task_created"] is not None


# Test task creation and retrieval if there is any task to do (without doing the task)
# head /tasks/get/to_do
def test_tasks_to_do_head(test_client: TestClient):
    task_data_list = [
        {
            "task_status": "queued",
            "task_type": "scrap_filmweb_user",
            "task_job": "sample_user",
            "task_created": "2021-01-01T00:00:00",
            "task_started": "2021-01-01T00:00:00",
            "task_finished": "2021-01-01T00:00:00",
        },
        {
            "task_status": "queued",
            "task_type": "scrap_filmweb_movie",
            "task_job": "283",
            "task_created": "2021-01-01T00:00:00",
            "task_started": "2021-01-01T00:00:00",
            "task_finished": "2021-01-01T00:00:00",
        },
        {
            "task_status": "queued",
            "task_type": "scrap_filmweb_user_watched_series",
            "task_job": "sample_user",
            "task_created": "2021-01-01T00:00:00",
            "task_started": "2021-01-01T00:00:00",
            "task_finished": "2021-01-01T00:00:00",
        },
    ]

    for task_data in task_data_list:
        response = test_client.post("/tasks/create", json=task_data)
        assert response.status_code == 200

    task_types_and_status_codes = [
        (["scrap_filmweb_user"], 200),
        (["scrap_filmweb_movie"], 200),
        (["scrap_filmweb_user_watched_series"], 200),
        (["scrap_filmweb_user_watched_series", "scrap_filmweb_movie"], 200),
        (
            [
                "scrap_filmweb_user",
                "scrap_filmweb_movie",
                "scrap_filmweb_user_watched_series",
            ],
            200,
        ),
        (
            [
                "scrap_filmweb_user",
                "scrap_filmweb_movie",
                "scrap_filmweb_user_watched_series",
                "scrap_filmweb_series",
            ],
            200,
        ),
        ([], 422),
        ([""], 422),
        (["hello"], 422),
        (["scrap_filmweb_user_watched_movies"], 404),
        (["scrap_filmweb_series", "scrap_filmweb_user_watched_movies"], 404),
    ]

    for task_types, expected_status in task_types_and_status_codes:
        response = test_client.head("/tasks/get/to_do", params={"task_types": task_types})
        assert response.status_code == expected_status


# get /tasks/get/to_do
def test_tasks_to_do_get(test_client: TestClient):
    task_data_list = [
        {
            "task_status": "queued",
            "task_type": "scrap_filmweb_user",
            "task_job": "sample_user",
            "task_created": "2021-01-01T00:00:00",
            "task_started": "2021-01-01T00:00:00",
            "task_finished": "2021-01-01T00:00:00",
        },
        {
            "task_status": "queued",
            "task_type": "scrap_filmweb_movie",
            "task_job": "283",
            "task_created": "2021-01-01T00:00:00",
            "task_started": "2021-01-01T00:00:00",
            "task_finished": "2021-01-01T00:00:00",
        },
        {
            "task_status": "queued",
            "task_type": "scrap_filmweb_user_watched_series",
            "task_job": "sample_user",
            "task_created": "2021-01-01T00:00:00",
            "task_started": "2021-01-01T00:00:00",
            "task_finished": "2021-01-01T00:00:00",
        },
    ]

    for task_data in task_data_list:
        response = test_client.post("/tasks/create", json=task_data)
        assert response.status_code == 200

    for task_data in task_data_list:
        response = test_client.get("/tasks/get/to_do", params={"task_types": [task_data["task_type"]]})
        assert response.status_code == 200

        task = response.json()

        assert task["task_id"] > 0
        assert task["task_status"] in {status.value for status in schemas.TaskStatus}
        assert task["task_type"] == task_data["task_type"]
        assert task["task_job"] == task_data["task_job"]
        assert task["task_created"] is not None


# get /tasks/create
def test_task_update_task_status(test_client: TestClient):
    task_data = {
        "task_status": "queued",
        "task_type": "scrap_filmweb_user",
        "task_job": "sample_user",
        "task_created": "2021-01-01T00:00:00",
        "task_started": "2021-01-01T00:00:00",
        "task_finished": "2021-01-01T00:00:00",
    }

    response = test_client.post("/tasks/create", json=task_data)
    task = response.json()

    assert response.status_code == 200

    logging.debug(task)

    task_status_all = list(schemas.TaskStatus.__members__.items())

    logging.debug(task_status_all)

    seen_running = False
    seen_completed = False

    for task_status in task_status_all:

        logging.info(f"Updating task status to (id: {task['task_id']}, status: {task_status[1].value})")

        response = test_client.get(f"/tasks/update/status/{task['task_id']}/{task_status[1].value}")
        assert response.status_code == 200

        updated_task = response.json()

        assert updated_task["task_id"] == task["task_id"]
        assert updated_task["task_status"] == task_status[1].value
        assert updated_task["task_type"] == task["task_type"]
        assert updated_task["task_job"] == task["task_job"]
        assert updated_task["task_created"] == task["task_created"]

        # task_started is stamped on 'running' and task_finished on 'completed';
        # crud.__change_task_status never clears them again.
        if task_status[1] == schemas.TaskStatus.RUNNING:
            seen_running = True
            assert updated_task["task_started"] is not None
        if task_status[1] == schemas.TaskStatus.COMPLETED:
            seen_completed = True
            assert updated_task["task_finished"] is not None
        if not seen_running:
            assert updated_task["task_started"] is None
        if not seen_completed:
            assert updated_task["task_finished"] is None


# get /tasks/new/scrap/filmweb/users/movies
def test_tasks_new_scrap_filmweb_users_movies(test_client: TestClient):
    response = test_client.get("/tasks/new/scrap/filmweb/users/movies")
    assert response.status_code == 200

    assert response.json() is True

    # check if there are any tasks in the database
    response = test_client.head("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_user"]})
    assert response.status_code == 404

    # create users and filmweb mappings
    test_users = [
        {"discord_id": 128903712},
        {"discord_id": 128903713},
        {"discord_id": 128903714},
        {"discord_id": 128903715},
    ]

    test_filmweb_nicknames = [
        "arek",
        "marek",
        "darek",
        "jarek",
    ]

    # create users
    created_user_ids = []
    for user in test_users:
        response = test_client.post("/users/create", json=user)
        assert response.status_code == 200
        created_user_ids.append(response.json()["id"])

    # map users to filmweb ids; the Filmweb id lookup is patched out so the test stays offline
    with patch("filman_server.routes.filmweb._fetch_filmweb_user_id", return_value=12345):
        for filmweb_id, user_id in zip(test_filmweb_nicknames, created_user_ids):
            response = test_client.post(
                "/filmweb/user/mapping/set",
                json={"user_id": user_id, "filmweb_id": filmweb_id},
            )
            assert response.status_code == 200

    response = test_client.get("/tasks/new/scrap/filmweb/users/movies")
    assert response.status_code == 200
    assert response.json() is True

    response = test_client.head("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_user_watched_movies"]})
    assert response.status_code == 200

    with freeze_time("2023-01-01 12:00:00") as frozen_time:
        response = test_client.get(
            "/tasks/get/to_do",
            params={"task_types": ["scrap_filmweb_user_watched_movies"]},
        )
        assert response.status_code == 200
        # Mapping users already queued their full-sync tasks, so ids do not start at 1.
        first_task_id = response.json()["task_id"]
        assert response.json()["task_status"] == "running"
        assert response.json()["task_type"] == "scrap_filmweb_user_watched_movies"
        # task_job order depends on the DB scan order, so only require a valid mapping job
        first_task_job = response.json()["task_job"]
        assert first_task_job in test_filmweb_nicknames
        assert response.json()["task_created"] is not None
        assert response.json()["task_started"] is not None

        frozen_time.tick(delta=61)

        response = test_client.get("/tasks/update/stuck/1")
        assert response.status_code == 200
        assert response.json() is True

        response = test_client.get(
            "/tasks/get/to_do",
            params={"task_types": ["scrap_filmweb_user_watched_movies"]},
        )
        assert response.status_code == 200
        assert response.json()["task_id"] == first_task_id

        frozen_time.tick(delta=61)

        response = test_client.get("/tasks/update/old/1")
        assert response.status_code == 200
        assert response.json() is True

        response = test_client.get(
            "/tasks/get/to_do",
            params={"task_types": ["scrap_filmweb_user_watched_movies"]},
        )
        assert response.status_code == 200
        assert response.json()["task_id"] == first_task_id + 1
        assert response.json()["task_job"] in set(test_filmweb_nicknames) - {first_task_job}


# get /tasks/new/scrap/filmweb/movies
def test_tasks_new_scrap_filmweb_movies(test_client: TestClient):

    response = test_client.get("/tasks/new/scrap/filmweb/movies")
    assert response.status_code == 200

    assert response.json() is True

    # check if there are any tasks in the database
    response = test_client.head("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_movie"]})
    assert response.status_code == 404

    # add some movies to fimweb database
    test_movies_data = [
        {
            "id": 628,
            "title": "Matrix",
            "year": 1999,
            "poster_url": "https://fwcdn.pl/fpo/06/28/628/7685907_1.10.webp",
            "community_rate": 7.6,
            "critics_rate": 8.0,
        },
        {
            "id": 1,
            "title": "Paragraf 187",
            "year": 1997,
            "poster_url": "https://fwcdn.pl/fpo/00/01/1/7418875_1.10.webp",
            "community_rate": 7.3,
            "critics_rate": 7.0,
        },
        {
            "id": 2,
            "title": "Adwokat diabła",
            "year": 1997,
            "poster_url": "https://fwcdn.pl/fpo/00/02/2/6956729_1.10.webp",
            "community_rate": 7.9,
            "critics_rate": 7.0,
        },
    ]

    for movie in test_movies_data:
        response = test_client.post("/filmweb/media", json={**movie, "media_type": "film"})
        assert response.status_code == 200
        assert response.json()["id"] == movie["id"]
        assert response.json()["title"] == movie["title"]

    response = test_client.get("/tasks/new/scrap/filmweb/movies")
    assert response.status_code == 200
    assert response.json() is True

    response = test_client.head("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_movie"]})
    assert response.status_code == 200

    with freeze_time("2023-01-01 12:00:00") as frozen_time:
        response = test_client.get("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_movie"]})
        assert response.status_code == 200
        assert response.json()["task_id"] == 1
        assert response.json()["task_status"] == "running"
        assert response.json()["task_type"] == "scrap_filmweb_movie"
        assert response.json()["task_job"] == "1"
        assert response.json()["task_created"] is not None
        assert response.json()["task_started"] is not None

        frozen_time.tick(delta=61)

        response = test_client.get("/tasks/update/stuck/1")
        assert response.status_code == 200
        assert response.json() is True

        response = test_client.get("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_movie"]})
        assert response.status_code == 200
        assert response.json()["task_id"] == 1

        frozen_time.tick(delta=61)

        response = test_client.get("/tasks/update/old/1")
        assert response.status_code == 200
        assert response.json() is True

        response = test_client.get("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_movie"]})
        assert response.status_code == 200
        assert response.json()["task_id"] == 2


def test_bulk_task_creation_skips_active_duplicates(test_client: TestClient):
    movie = {
        "id": 628,
        "media_type": "film",
        "title": "Matrix",
        "year": 1999,
        "poster_url": "https://fwcdn.pl/fpo/06/28/628/7685907_1.10.webp",
        "community_rate": 7.6,
        "critics_rate": 8.0,
    }
    assert test_client.post("/filmweb/media", json=movie).status_code == 200

    assert test_client.get("/tasks/new/scrap/filmweb/movies").status_code == 200
    assert test_client.get("/tasks/new/scrap/filmweb/movies").status_code == 200

    first = test_client.get("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_movie"]})
    assert first.status_code == 200
    assert first.json()["task_job"] == "628"

    # Second call while first task is still running should not enqueue a duplicate
    assert test_client.get("/tasks/new/scrap/filmweb/movies").status_code == 200
    second = test_client.get("/tasks/get/to_do", params={"task_types": ["scrap_filmweb_movie"]})
    assert second.status_code == 404


def test_tasks_summary(test_client: TestClient):
    task_data_list = [
        {
            "task_status": "queued",
            "task_type": "scrap_filmweb_movie",
            "task_job": "1",
        },
        {
            "task_status": "running",
            "task_type": "scrap_filmweb_series",
            "task_job": "2",
        },
        {
            "task_status": "completed",
            "task_type": "scrap_filmweb_user",
            "task_job": "3",
        },
    ]

    for task_data in task_data_list:
        response = test_client.post("/tasks/create", json=task_data)
        assert response.status_code == 200

    response = test_client.get("/tasks/summary")
    assert response.status_code == 200

    data = response.json()
    assert data["total"] == 3
    assert data["by_status"]["queued"] == 1
    assert data["by_status"]["running"] == 1
    assert data["by_status"]["completed"] == 1
    assert data["by_status"]["error"] == 0
    assert len(data["running"]) == 1
    assert len(data["queued"]) == 1
    assert len(data["oldest"]) == 3
    assert len(data["newest"]) == 3
    assert data["ghost_tasks"]["orphan_notifications"] == 0
    assert data["ghost_tasks"]["unscraped_media_without_task"] == 0
    assert data["ghost_tasks"]["unknown_or_legacy_tasks"] == 0
    assert data["health"]["stalled"] is False
    assert data["health"]["completed_last_15m"] == 0
    assert data["health"]["completed_last_60m"] == 0
    assert data["health"]["tasks_per_minute"] == 0.0
    assert data["health"]["eta_minutes"] is None
    assert data["health"]["recent_errors"] == []
    assert data["health"]["stuck_running_count"] == 0
    assert data["health"]["oldest_queued_priority_age_seconds"] is None
    assert data["health"]["oldest_queued_scrap_age_seconds"] is not None


@pytest.mark.parametrize(
    ("limit", "expected_status"),
    [(0, 422), (21, 422), (1, 200), (20, 200)],
)
def test_tasks_summary_limit_validation(test_client: TestClient, limit: int, expected_status: int):
    response = test_client.get("/tasks/summary", params={"limit": limit})

    assert response.status_code == expected_status


def test_tasks_summary_limit_one_returns_single_oldest_and_newest(test_client: TestClient):
    for job in ("1", "2", "3"):
        response = test_client.post(
            "/tasks/create",
            json={"task_status": "queued", "task_type": "scrap_filmweb_movie", "task_job": job},
        )
        assert response.status_code == 200

    response = test_client.get("/tasks/summary", params={"limit": 1})
    assert response.status_code == 200

    data = response.json()
    assert data["total"] == 3
    assert len(data["queued"]) == 3
    assert len(data["oldest"]) == 1
    assert len(data["newest"]) == 1
    assert data["oldest"][0]["task_id"] == 1
    assert data["newest"][0]["task_id"] == 3


def test_tasks_summary_orphan_notifications(test_client: TestClient):
    media = {"id": 100, "media_type": "film", "title": "Orphan Movie"}
    assert test_client.post("/filmweb/media", json=media).status_code == 200

    notification_task = {
        "task_status": "queued",
        "task_type": "send_discord_notification",
        "task_job": "user,film,100",
    }
    assert test_client.post("/tasks/create", json=notification_task).status_code == 200

    data = test_client.get("/tasks/summary").json()
    assert data["ghost_tasks"]["orphan_notifications"] == 1
    assert data["ghost_tasks"]["orphan_notification_examples"][0]["media_id"] == 100
    assert data["ghost_tasks"]["unscraped_media_without_task"] == 1

    scrap_task = {
        "task_status": "queued",
        "task_type": "scrap_filmweb_movie",
        "task_job": "100",
    }
    assert test_client.post("/tasks/create", json=scrap_task).status_code == 200

    data = test_client.get("/tasks/summary").json()
    assert data["ghost_tasks"]["orphan_notifications"] == 0
    assert data["ghost_tasks"]["unscraped_media_without_task"] == 0


def test_tasks_refresh_filmweb_users_watched(test_client: TestClient):
    # No mapped users yet -> endpoint succeeds but queues nothing
    assert test_client.get("/tasks/new/refresh/filmweb/users/movies").status_code == 200
    assert (
        test_client.head(
            "/tasks/get/to_do", params={"task_types": ["refresh_filmweb_user_watched_movies"]}
        ).status_code
        == 404
    )

    user_resp = test_client.post("/users/create", json={"discord_id": 554433221})
    assert user_resp.status_code == 200
    with patch("filman_server.routes.filmweb._fetch_filmweb_user_id", return_value=4321):
        map_resp = test_client.post(
            "/filmweb/user/mapping/set",
            json={"user_id": user_resp.json()["id"], "filmweb_id": "refresh_user"},
        )
    assert map_resp.status_code == 200

    assert test_client.get("/tasks/new/refresh/filmweb/users/movies").status_code == 200
    assert test_client.get("/tasks/new/refresh/filmweb/users/series").status_code == 200

    # Duplicate while still queued/running is skipped by _create_bulk_tasks
    assert test_client.get("/tasks/new/refresh/filmweb/users/movies").status_code == 200

    movies_task = test_client.get(
        "/tasks/get/to_do", params={"task_types": ["refresh_filmweb_user_watched_movies"]}
    )
    assert movies_task.status_code == 200
    assert movies_task.json()["task_job"] == "refresh_user"
    assert movies_task.json()["task_type"] == "refresh_filmweb_user_watched_movies"

    # Only one movies task exists (deduplicated), so the queue is now empty
    assert (
        test_client.head(
            "/tasks/get/to_do", params={"task_types": ["refresh_filmweb_user_watched_movies"]}
        ).status_code
        == 404
    )

    series_task = test_client.get(
        "/tasks/get/to_do", params={"task_types": ["refresh_filmweb_user_watched_series"]}
    )
    assert series_task.status_code == 200
    assert series_task.json()["task_job"] == "refresh_user"
    assert series_task.json()["task_type"] == "refresh_filmweb_user_watched_series"

