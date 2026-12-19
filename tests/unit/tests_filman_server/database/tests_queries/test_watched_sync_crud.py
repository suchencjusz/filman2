import datetime

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import filman_server.database.crud as crud
import filman_server.database.models as models
import filman_server.database.schemas as schemas
from filman_crawler.tasks import utils

OLD_REFRESH = datetime.datetime(2025, 1, 1, 12, 0, 0)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")
    models.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()

    user = models.User(id=1, discord_id=123456789)
    session.add(user)
    session.flush()
    session.add(models.FilmWebUserMapping(user_id=user.id, filmweb_id="fw_user"))
    session.add_all(
        [
            models.FilmWebMedia(id=101, media_type="film", title="Known, rate changes"),
            models.FilmWebMedia(id=102, media_type="film", title="Known, unchanged"),
            models.FilmWebMedia(id=103, media_type="film", title="Deleted on Filmweb"),
            models.FilmWebMedia(id=201, media_type="serial", title="Show"),
        ]
    )
    session.add_all(
        [
            models.FilmWebUserWatched(
                id_media=101, filmweb_id="fw_user", rate=6, comment="keep me", updated_at=OLD_REFRESH
            ),
            models.FilmWebUserWatched(
                id_media=102,
                filmweb_id="fw_user",
                rate=8,
                date=datetime.datetime(2020, 5, 5),
                updated_at=OLD_REFRESH,
            ),
            models.FilmWebUserWatched(id_media=103, filmweb_id="fw_user", rate=3, updated_at=OLD_REFRESH),
            models.FilmWebUserWatched(id_media=201, filmweb_id="fw_user", rate=9, updated_at=OLD_REFRESH),
        ]
    )
    session.commit()

    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _payload(items, remove_missing=False, media_type="film", filmweb_id="fw_user"):
    return schemas.FilmWebUserWatchedSync(
        filmweb_id=filmweb_id,
        media_type=media_type,
        items=[schemas.FilmWebUserWatchedSyncItem(**item) for item in items],
        remove_missing=remove_missing,
    )


def _row(session, media_id):
    return session.query(models.FilmWebUserWatched).filter_by(filmweb_id="fw_user", id_media=media_id).one_or_none()


def test_sync_creates_missing_titles_for_refresh_rotation(db_session):
    date = datetime.datetime(2019, 3, 3, 20, 0, 0)
    result, created = crud.sync_user_watched(
        db_session,
        _payload(
            [
                {"id_media": 101, "rate": 6},
                {"id_media": 102, "rate": 8},
                {"id_media": 103, "rate": 3},
                {"id_media": 900, "rate": 7, "date": date},
                {"id_media": 901, "rate": None},
            ]
        ),
    )

    assert created == [900, 901]
    assert (result.created, result.updated, result.removed, result.total) == (2, 0, 0, 5)

    new_row = _row(db_session, 900)
    assert new_row.rate == 7
    assert new_row.date == date
    # NULL updated_at puts the new rows first in the silent refresh rotation.
    assert new_row.updated_at is None
    assert crud.get_stale_user_watched_media_ids(db_session, "fw_user", "film", limit=2) == [900, 901]

    media = crud.get_media_by_id(db_session, 900)
    assert media.media_type == "film"
    assert media.metadata_updated_at is None


def test_sync_updates_rate_but_keeps_details_and_refresh_time(db_session):
    result, created = crud.sync_user_watched(
        db_session,
        _payload(
            [
                {"id_media": 101, "rate": 9, "date": datetime.datetime(2024, 1, 1)},
                {"id_media": 102, "rate": 8, "date": datetime.datetime(2024, 2, 2)},
                {"id_media": 103, "rate": None},
            ]
        ),
    )

    assert created == []
    assert result.updated == 1  # 101: rate changed + date filled in; 102 and 103 unchanged

    row = _row(db_session, 101)
    assert row.rate == 9
    assert row.date == datetime.datetime(2024, 1, 1)
    assert row.comment == "keep me"
    assert row.updated_at == OLD_REFRESH

    # An existing date is never overwritten; a missing rate never clears one.
    assert _row(db_session, 102).date == datetime.datetime(2020, 5, 5)
    assert _row(db_session, 103).rate == 3


def test_sync_removes_missing_only_when_requested_and_only_same_media_type(db_session):
    items = [{"id_media": 101, "rate": 6}, {"id_media": 102, "rate": 8}]

    result, _ = crud.sync_user_watched(db_session, _payload(items, remove_missing=False))
    assert result.removed == 0
    assert _row(db_session, 103) is not None

    result, _ = crud.sync_user_watched(db_session, _payload(items, remove_missing=True))
    assert result.removed == 1
    assert _row(db_session, 103) is None
    # The series row is not touched by a film sync.
    assert _row(db_session, 201) is not None


def test_sync_never_clears_history_on_empty_payload(db_session):
    result, created = crud.sync_user_watched(db_session, _payload([], remove_missing=True))
    assert (result.removed, created) == (0, [])
    assert db_session.query(models.FilmWebUserWatched).count() == 4


def test_sync_unknown_user_returns_none(db_session):
    assert crud.sync_user_watched(db_session, _payload([{"id_media": 1}], filmweb_id="nobody")) is None


def test_queue_full_sync_tasks_is_deduplicated(db_session):
    assert crud.queue_full_sync_for_user(db_session, "fw_user") is True
    assert crud.queue_full_sync_for_user(db_session, "fw_user") is True
    assert crud.create_sync_filmweb_users_watched_task(db_session, "film") is True

    tasks = db_session.query(models.Task).all()
    assert sorted((t.task_type, t.task_job) for t in tasks) == [
        (schemas.TaskTypes.SYNC_FILMWEB_USER_WATCHED_MOVIES.value, "fw_user"),
        (schemas.TaskTypes.SYNC_FILMWEB_USER_WATCHED_SERIES.value, "fw_user"),
    ]
    assert crud.queue_full_sync_for_user(db_session, "") is False


def test_stale_never_refreshed_only_returns_sync_backlog(db_session):
    crud.sync_user_watched(db_session, _payload([{"id_media": 900}, {"id_media": 901}, {"id_media": 101}]))

    assert crud.get_stale_user_watched_media_ids(
        db_session, "fw_user", "film", limit=50, never_refreshed_only=True
    ) == [900, 901]
    assert crud.get_stale_user_watched_media_ids(
        db_session, "fw_user", "serial", limit=50, never_refreshed_only=True
    ) == []


def test_refresh_tasks_run_after_new_votes_but_before_metadata(db_session):
    crud.queue_metadata_for_media_ids(db_session, [101], media_type="film")
    crud.queue_watched_refresh_for_user(db_session, "fw_user", "film")
    crud.create_scrap_filmweb_users_movies_task(db_session)
    all_types = list(schemas.TaskTypes)

    order = []
    while (task := crud.get_task_to_do(db_session, all_types)) is not None:
        order.append(task.task_type)

    assert order == [
        schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_MOVIES.value,
        schemas.TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES.value,
        schemas.TaskTypes.SCRAP_FILMWEB_MOVIE.value,
    ]


def test_watched_ids_are_filtered_by_type_and_need_a_mapping(db_session):
    assert sorted(crud.get_user_watched_ids(db_session, "fw_user", media_type="film")) == [101, 102, 103]
    assert crud.get_user_watched_ids(db_session, "fw_user", media_type="serial") == [201]
    assert sorted(crud.get_user_watched_ids(db_session, "fw_user")) == [101, 102, 103, 201]
    assert crud.get_user_watched_ids(db_session, "nobody") is None


def test_watched_history_loads_with_a_constant_number_of_queries(db_session):
    statements = []
    engine = db_session.get_bind()

    def count(*args):
        statements.append(args[2])

    db_session.expire_all()
    event.listen(engine, "before_cursor_execute", count)
    try:
        rows = crud.get_user_watched(db_session, filmweb_id="fw_user")
        assert [schemas.FilmWebUserWatched.model_validate(row).media.tags for row in rows] == [[]] * 4
    finally:
        event.remove(engine, "before_cursor_execute", count)

    # user and mapping lookup + watched rows joined with media + one query for all tags
    assert len(statements) <= 4, statements


@pytest.mark.parametrize(
    ("year", "end_year", "age_days", "stale"),
    [
        (datetime.date.today().year, None, 8, True),  # new release, past 7 days
        (datetime.date.today().year - 1, None, 6, False),
        (1999, None, 8, False),  # old film waits for 30 days
        (1999, None, 31, True),
        (2010, datetime.date.today().year, 8, True),  # series still airing
        (None, None, 8, True),  # unknown year counts as new
    ],
)
def test_metadata_ttl_depends_on_release_year(db_session, year, end_year, age_days, stale):
    updated = datetime.datetime.now() - datetime.timedelta(days=age_days)
    db_session.add(
        models.FilmWebMedia(id=900, media_type="film", year=year, end_year=end_year, metadata_updated_at=updated)
    )
    db_session.commit()

    queued = [media.id for media in crud._get_media_requiring_metadata_refresh(db_session, "film")]
    assert (900 in queued) is stale
    # the crawler applies the same rule before asking Filmweb
    assert utils.is_metadata_fresh(updated, year=year, end_year=end_year) is (not stale)
