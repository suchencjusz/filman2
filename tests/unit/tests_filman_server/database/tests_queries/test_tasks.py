from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from filman_server.database import crud, models, schemas
from filman_server.database.db import Base


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def _task(task_type, job, created, status=schemas.TaskStatus.QUEUED, started=None, finished=None):
    return models.Task(
        task_status=status,
        task_type=task_type,
        task_job=job,
        task_created=created,
        task_started=started,
        task_finished=finished,
    )


def test_task_queue_prioritizes_users_then_uses_created_and_id(db_session):
    created = datetime(2026, 1, 1, 12, 0, 0)
    tasks = [
        _task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, "movie-first", created),
        _task(
            schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_SERIES,
            "series-user",
            created + timedelta(days=2),
        ),
        _task(
            schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_MOVIES,
            "movies-user",
            created + timedelta(days=1),
        ),
        _task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, "movie-second", created),
    ]
    db_session.add_all(tasks)
    db_session.commit()

    selected = [crud.get_task_to_do(db_session, list(schemas.TaskTypes)) for _ in range(4)]
    assert [task.task_job for task in selected] == [
        "movies-user",
        "series-user",
        "movie-first",
        "movie-second",
    ]
    assert all(task.task_status == schemas.TaskStatus.RUNNING for task in selected)


def test_create_task_deduplicates_only_active_tasks(db_session):
    task = schemas.TaskCreate(
        task_status=schemas.TaskStatus.QUEUED,
        task_type=schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
        task_job="628",
    )
    first = crud.create_task(db_session, task)
    assert crud.create_task(db_session, task).task_id == first.task_id

    crud.update_task_status(db_session, first.task_id, schemas.TaskStatus.RUNNING)
    assert crud.create_task(db_session, task).task_id == first.task_id
    assert db_session.query(models.Task).count() == 1

    crud.update_task_status(db_session, first.task_id, schemas.TaskStatus.COMPLETED)
    assert crud.create_task(db_session, task).task_id != first.task_id
    assert db_session.query(models.Task).count() == 2


@pytest.mark.parametrize(
    ("media_type", "task_type", "create_tasks"),
    [
        ("film", schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, crud.create_scrap_filmweb_movies_task),
        ("serial", schemas.TaskTypes.SCRAP_FILMWEB_SERIES, crud.create_scrap_filmweb_series_task),
    ],
)
def test_bulk_scrap_skips_metadata_fresh_for_seven_days(
    db_session, media_type, task_type, create_tasks
):
    now = datetime.now()
    db_session.add_all(
        [
            models.FilmWebMedia(id=1, media_type=media_type, metadata_updated_at=now - timedelta(days=6)),
            models.FilmWebMedia(id=2, media_type=media_type, metadata_updated_at=now - timedelta(days=8)),
            models.FilmWebMedia(id=3, media_type=media_type, metadata_updated_at=None),
        ]
    )
    db_session.commit()

    assert create_tasks(db_session) is True
    queued = db_session.query(models.Task).filter(models.Task.task_type == task_type).all()
    assert {task.task_job for task in queued} == {"2", "3"}


def test_update_old_tasks_deletes_only_completed_and_error(db_session):
    old = datetime.now() - timedelta(hours=1)
    for status in schemas.TaskStatus:
        db_session.add(_task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, status.value, old, status))
    db_session.commit()

    assert crud.update_old_tasks(db_session, minutes=30) is True
    remaining = db_session.query(models.Task).all()
    assert {task.task_status for task in remaining} == {
        schemas.TaskStatus.QUEUED,
        schemas.TaskStatus.RUNNING,
    }


def test_get_tasks_summary(db_session):
    created = datetime(2026, 1, 1, 12, 0, 0)
    tasks = [
        _task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, "movie-1", created),
        _task(
            schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
            "movie-2",
            created + timedelta(minutes=1),
            schemas.TaskStatus.RUNNING,
        ),
        _task(
            schemas.TaskTypes.SCRAP_FILMWEB_SERIES,
            "series-1",
            created + timedelta(minutes=2),
            schemas.TaskStatus.COMPLETED,
        ),
        _task(
            schemas.TaskTypes.SCRAP_FILMWEB_SERIES,
            "series-2",
            created + timedelta(minutes=3),
            schemas.TaskStatus.ERROR,
        ),
        _task(
            schemas.TaskTypes.SEND_DISCORD_NOTIFICATION,
            "notif-1",
            created + timedelta(minutes=4),
        ),
    ]
    db_session.add_all(tasks)
    db_session.commit()

    summary = crud.get_tasks_summary(db_session)

    assert summary["total"] == 5
    assert summary["by_status"]["queued"] == 2
    assert summary["by_status"]["running"] == 1
    assert summary["by_status"]["completed"] == 1
    assert summary["by_status"]["error"] == 1
    assert summary["by_type"]["scrap_filmweb_movie"] == 2
    assert summary["by_type"]["scrap_filmweb_series"] == 2
    assert summary["by_type"]["send_discord_notification"] == 1
    assert [task.task_job for task in summary["running"]] == ["movie-2"]
    assert [task.task_job for task in summary["queued"]] == ["movie-1", "notif-1"]
    assert [task.task_job for task in summary["oldest"]] == ["movie-1", "movie-2", "series-1"]
    assert [task.task_job for task in summary["newest"]] == ["notif-1", "series-2", "series-1"]


def test_get_tasks_summary_defaults_for_empty_database(db_session):
    summary = crud.get_tasks_summary(db_session, limit=5)

    assert summary["total"] == 0
    assert summary["by_status"] == {status.value: 0 for status in schemas.TaskStatus}
    assert summary["by_type"] == {task_type.value: 0 for task_type in schemas.TaskTypes}
    assert summary["running"] == []
    assert summary["queued"] == []
    assert summary["oldest"] == []
    assert summary["newest"] == []


def test_get_tasks_summary_honours_limit(db_session):
    created = datetime(2026, 1, 1, 12, 0, 0)
    db_session.add_all(
        [
            _task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, f"movie-{i}", created + timedelta(minutes=i))
            for i in range(5)
        ]
    )
    db_session.commit()

    summary = crud.get_tasks_summary(db_session, limit=1)

    assert len(summary["oldest"]) == 1
    assert len(summary["newest"]) == 1
    assert summary["oldest"][0].task_job == "movie-0"
    assert summary["newest"][0].task_job == "movie-4"


def test_get_task_to_do_head_does_not_change_status(db_session):
    created = datetime(2026, 1, 1, 12, 0, 0)
    db_session.add(_task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, "628", created))
    db_session.commit()

    found = crud.get_task_to_do(db_session, [schemas.TaskTypes.SCRAP_FILMWEB_MOVIE], head=True)
    assert found.task_job == "628"
    db_session.refresh(found)
    assert found.task_status == schemas.TaskStatus.QUEUED
    assert found.task_started is None

    taken = crud.get_task_to_do(db_session, [schemas.TaskTypes.SCRAP_FILMWEB_MOVIE])
    assert taken.task_status == schemas.TaskStatus.RUNNING
    assert taken.task_started is not None


def test_get_task_to_do_returns_none_for_empty_task_types(db_session):
    db_session.add(_task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, "628", datetime(2026, 1, 1, 12, 0, 0)))
    db_session.commit()

    assert crud.get_task_to_do(db_session, []) is None


def test_remove_completed_tasks_deletes_only_completed(db_session):
    created = datetime(2026, 1, 1, 12, 0, 0)
    for status in schemas.TaskStatus:
        db_session.add(_task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, status.value, created, status))
    db_session.commit()

    crud.remove_completed_tasks(db_session)

    remaining = {task.task_status for task in db_session.query(models.Task).all()}
    assert remaining == {
        schemas.TaskStatus.QUEUED,
        schemas.TaskStatus.RUNNING,
        schemas.TaskStatus.ERROR,
    }


def test_update_stuck_tasks_respects_boundary_and_clears_started(db_session):
    now = datetime.now()
    db_session.add_all(
        [
            models.Task(
                task_status=schemas.TaskStatus.RUNNING,
                task_type=schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
                task_job="stuck",
                task_created=now - timedelta(minutes=30),
                task_started=now - timedelta(minutes=16),
            ),
            models.Task(
                task_status=schemas.TaskStatus.RUNNING,
                task_type=schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
                task_job="recent",
                task_created=now,
                task_started=now - timedelta(minutes=5),
            ),
            models.Task(
                task_status=schemas.TaskStatus.RUNNING,
                task_type=schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
                task_job="no-start",
                task_created=now,
                task_started=None,
            ),
        ]
    )
    db_session.commit()

    assert crud.update_stuck_tasks(db_session, minutes=15) is True

    by_job = {task.task_job: task for task in db_session.query(models.Task).all()}
    assert by_job["stuck"].task_status == schemas.TaskStatus.QUEUED
    assert by_job["stuck"].task_started is None
    assert by_job["recent"].task_status == schemas.TaskStatus.RUNNING
    assert by_job["no-start"].task_status == schemas.TaskStatus.RUNNING


def test_create_bulk_tasks_deduplicates_and_allows_requeue(db_session):
    assert crud._create_bulk_tasks(db_session, schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, []) is True
    assert db_session.query(models.Task).count() == 0

    assert crud._create_bulk_tasks(db_session, schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, ["628", "628", "1"]) is True
    jobs = [task.task_job for task in db_session.query(models.Task).order_by(models.Task.task_id).all()]
    assert jobs == ["628", "1"]

    # active (queued/running) duplicates are skipped
    crud._create_bulk_tasks(db_session, schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, ["628"])
    assert db_session.query(models.Task).count() == 2

    # finished tasks do not block a new run
    for task in db_session.query(models.Task).all():
        crud.update_task_status(db_session, task.task_id, schemas.TaskStatus.COMPLETED)
    crud._create_bulk_tasks(db_session, schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, ["628"])
    assert db_session.query(models.Task).count() == 3


def test_scrap_task_creators_are_noop_without_mappings_or_media(db_session):
    assert crud.create_scrap_filmweb_users_movies_task(db_session) is True
    assert crud.create_scrap_filmweb_users_series_task(db_session) is True
    assert crud.create_scrap_filmweb_movies_task(db_session) is True
    assert crud.create_scrap_filmweb_series_task(db_session) is True
    assert db_session.query(models.Task).count() == 0


def test_metadata_refresh_uses_seven_day_cutoff_and_media_type(db_session):
    now = datetime.now()
    db_session.add_all(
        [
            # 1 second inside the 7 day window -> fresh
            models.FilmWebMedia(
                id=1,
                media_type="film",
                metadata_updated_at=now - timedelta(days=7) + timedelta(seconds=1),
            ),
            # just past the 7 day window -> stale
            models.FilmWebMedia(
                id=2,
                media_type="film",
                metadata_updated_at=now - timedelta(days=7, seconds=1),
            ),
            models.FilmWebMedia(id=3, media_type="serial", metadata_updated_at=None),
            models.FilmWebMedia(id=4, media_type="serial", metadata_updated_at=now),
        ]
    )
    db_session.commit()

    assert [media.id for media in crud._get_media_requiring_metadata_refresh(db_session, "film")] == [2]
    assert [media.id for media in crud._get_media_requiring_metadata_refresh(db_session, "serial")] == [3]


def test_get_tasks_summary_diagnostics(db_session):
    now = datetime.now()
    db_session.add_all(
        [
            models.FilmWebMedia(id=100, media_type="film", metadata_updated_at=None),
            models.FilmWebMedia(id=101, media_type="film", metadata_updated_at=now),
        ]
    )
    db_session.add_all(
        [
            _task(
                schemas.TaskTypes.SEND_DISCORD_NOTIFICATION,
                "user,film,100",
                now - timedelta(minutes=5),
            ),
            _task(
                schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_MOVIES,
                "user",
                now - timedelta(minutes=10),
            ),
            _task(
                schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
                "200",
                now - timedelta(minutes=3),
            ),
            _task(
                schemas.TaskTypes.SCRAP_FILMWEB_USER,
                "legacy",
                now - timedelta(minutes=1),
            ),
            _task(
                schemas.TaskTypes.SCRAP_FILMWEB_SERIES,
                "300",
                now - timedelta(minutes=20),
                schemas.TaskStatus.RUNNING,
                started=now - timedelta(minutes=20),
            ),
            _task(
                schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
                "400",
                now - timedelta(minutes=30),
                schemas.TaskStatus.COMPLETED,
                finished=now - timedelta(minutes=5),
            ),
            _task(
                schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
                "401",
                now - timedelta(minutes=40),
                schemas.TaskStatus.COMPLETED,
                finished=now - timedelta(minutes=30),
            ),
            _task(
                schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
                "500",
                now - timedelta(minutes=2),
                schemas.TaskStatus.ERROR,
            ),
        ]
    )
    db_session.commit()

    summary = crud.get_tasks_summary(db_session)
    ghost = summary["ghost_tasks"]
    health = summary["health"]

    assert ghost["orphan_notifications"] == 1
    assert ghost["orphan_notification_examples"][0]["media_id"] == 100
    assert ghost["orphan_notification_examples"][0]["task_id"] > 0
    assert ghost["unscraped_media_without_task"] == 1
    assert ghost["unknown_or_legacy_tasks"] == 1
    assert health["stuck_running_count"] == 1
    assert health["stuck_running_longest_seconds"] >= 1200
    assert health["oldest_queued_priority_age_seconds"] >= 600
    assert health["oldest_queued_scrap_age_seconds"] >= 180
    assert health["completed_last_15m"] == 1
    assert health["completed_last_60m"] == 2
    assert health["tasks_per_minute"] == round(1 / 15.0, 2)
    assert health["eta_minutes"] == round(len(summary["queued"]) / health["tasks_per_minute"], 1)
    assert health["stalled"] is False
    assert [task.task_job for task in health["recent_errors"]] == ["500"]


def test_get_tasks_summary_orphan_ignored_when_scrap_active(db_session):
    now = datetime.now()
    db_session.add(models.FilmWebMedia(id=100, media_type="film", metadata_updated_at=None))
    db_session.add_all(
        [
            _task(schemas.TaskTypes.SEND_DISCORD_NOTIFICATION, "user,film,100", now),
            _task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, "100", now),
        ]
    )
    db_session.commit()

    summary = crud.get_tasks_summary(db_session)

    assert summary["ghost_tasks"]["orphan_notifications"] == 0
    assert summary["ghost_tasks"]["unscraped_media_without_task"] == 0


def test_get_tasks_summary_stalled(db_session):
    now = datetime.now()
    db_session.add(_task(schemas.TaskTypes.SCRAP_FILMWEB_MOVIE, "1", now - timedelta(minutes=5)))
    db_session.commit()

    summary = crud.get_tasks_summary(db_session)

    assert summary["health"]["stalled"] is True
    assert summary["health"]["tasks_per_minute"] == 0.0
    assert summary["health"]["eta_minutes"] is None


def test_get_tasks_summary_clean_queue(db_session):
    summary = crud.get_tasks_summary(db_session)

    assert summary["total"] == 0
    assert summary["ghost_tasks"] == {
        "orphan_notifications": 0,
        "orphan_notification_examples": [],
        "unscraped_media_without_task": 0,
        "unknown_or_legacy_tasks": 0,
    }
    assert summary["health"]["stalled"] is False
    assert summary["health"]["tasks_per_minute"] == 0.0
    assert summary["health"]["eta_minutes"] is None
    assert summary["health"]["recent_errors"] == []
