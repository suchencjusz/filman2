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


def _task(task_type, job, created, status=schemas.TaskStatus.QUEUED):
    return models.Task(
        task_status=status,
        task_type=task_type,
        task_job=job,
        task_created=created,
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
