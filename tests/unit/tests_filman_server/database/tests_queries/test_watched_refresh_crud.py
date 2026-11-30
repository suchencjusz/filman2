import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import filman_server.database.crud as crud
import filman_server.database.models as models
import filman_server.database.schemas as schemas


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
            models.FilmWebMedia(id=101, media_type="film", title="Never refreshed"),
            models.FilmWebMedia(id=102, media_type="film", title="Old refresh"),
            models.FilmWebMedia(id=103, media_type="film", title="Fresh refresh"),
            models.FilmWebMedia(id=201, media_type="serial", title="Show"),
        ]
    )
    session.commit()

    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_stale_rotation_returns_never_refreshed_first_then_oldest(db_session):
    session = db_session
    session.add_all(
        [
            models.FilmWebUserWatched(id_media=101, filmweb_id="fw_user", rate=8),
            models.FilmWebUserWatched(
                id_media=102,
                filmweb_id="fw_user",
                rate=7,
                updated_at=datetime.datetime(2024, 1, 1, 12, 0, 0),
            ),
            models.FilmWebUserWatched(
                id_media=103,
                filmweb_id="fw_user",
                rate=6,
                updated_at=datetime.datetime(2025, 6, 1, 12, 0, 0),
            ),
            models.FilmWebUserWatched(id_media=201, filmweb_id="fw_user", rate=9),
        ]
    )
    session.commit()

    # Simulate rows that predate the column (migration leaves them NULL)
    session.query(models.FilmWebUserWatched).filter(
        models.FilmWebUserWatched.id_media.in_([101, 201])
    ).update({models.FilmWebUserWatched.updated_at: None}, synchronize_session=False)
    session.commit()

    # NULLS FIRST: 101 was never refreshed, then 102 (oldest), then 103 (newest)
    assert crud.get_stale_user_watched_media_ids(session, "fw_user", media_type="film") == [101, 102, 103]

    # limit + media_type filter keep the same ordering
    assert crud.get_stale_user_watched_media_ids(session, "fw_user", media_type="film", limit=1) == [101]
    assert crud.get_stale_user_watched_media_ids(session, "fw_user", media_type="serial") == [201]

    # unknown user / non-positive limit return no ids
    assert crud.get_stale_user_watched_media_ids(session, "other_user", media_type="film") == []
    assert crud.get_stale_user_watched_media_ids(session, "fw_user", media_type="film", limit=0) == []


def test_create_or_update_overwrites_rate_and_clears_comment(db_session):
    session = db_session
    created = crud.create_or_update_user_watched(
        session,
        schemas.FilmWebUserWatchedCreate(
            id_media=101,
            filmweb_id="fw_user",
            media_type="film",
            date=datetime.datetime(2024, 3, 1, 20, 0, 0),
            rate=8,
            comment="Stary komentarz",
            favorite=True,
            seen_in_cinema=True,
        ),
    )
    assert created.rate == 8
    assert created.comment == "Stary komentarz"
    assert created.updated_at is not None

    updated = crud.create_or_update_user_watched(
        session,
        schemas.FilmWebUserWatchedCreate(
            id_media=101,
            filmweb_id="fw_user",
            media_type="film",
            date=datetime.datetime(2024, 3, 1, 20, 0, 0),
            rate=4,
            comment=None,
            favorite=False,
            seen_in_cinema=False,
        ),
    )

    assert updated.rate == 4
    assert updated.comment is None
    assert updated.favorite is False
    assert updated.seen_in_cinema is False
    assert session.query(models.FilmWebUserWatched).count() == 1


def test_updated_at_bumped_even_without_value_changes_and_queue_rotates(db_session):
    session = db_session
    old_refresh = datetime.datetime(2020, 1, 1, 12, 0, 0)
    other_refresh = datetime.datetime(2022, 1, 1, 12, 0, 0)
    session.add_all(
        [
            models.FilmWebUserWatched(
                id_media=102,
                filmweb_id="fw_user",
                date=datetime.datetime(2019, 5, 5, 18, 0, 0),
                rate=7,
                comment="Bez zmian",
                favorite=False,
                seen_in_cinema=True,
                updated_at=old_refresh,
            ),
            models.FilmWebUserWatched(id_media=103, filmweb_id="fw_user", rate=9, updated_at=other_refresh),
        ]
    )
    session.commit()

    # 102 is the stale one before the refresh
    assert crud.get_stale_user_watched_media_ids(session, "fw_user", media_type="film") == [102, 103]

    # Same values on purpose: the record must still move to the end of the queue
    crud.create_or_update_user_watched(
        session,
        schemas.FilmWebUserWatchedCreate(
            id_media=102,
            filmweb_id="fw_user",
            media_type="film",
            date=datetime.datetime(2019, 5, 5, 18, 0, 0),
            rate=7,
            comment="Bez zmian",
            favorite=False,
            seen_in_cinema=True,
        ),
    )
    session.expire_all()

    refreshed = session.query(models.FilmWebUserWatched).filter_by(id_media=102).one()
    assert refreshed.updated_at > old_refresh
    assert refreshed.comment == "Bez zmian"
    assert refreshed.seen_in_cinema is True

    assert crud.get_stale_user_watched_media_ids(session, "fw_user", media_type="film") == [103, 102]
