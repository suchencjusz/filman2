"""Edge-case coverage for crud helpers.

The other suites in this directory share a module-scoped database seeded once and
therefore depend on test execution order; this module creates a fresh in-memory
database per test so the cases below stay independent.
"""

import datetime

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


def _user(db_session, discord_id, filmweb_id=None):
    user = models.User(discord_id=discord_id)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    if filmweb_id is not None:
        db_session.add(models.FilmWebUserMapping(user_id=user.id, filmweb_id=filmweb_id))
        db_session.commit()

    return user


def test_get_user_prefers_id_over_filmweb_id_over_discord_id(db_session):
    first = _user(db_session, 111, filmweb_id="first")
    second = _user(db_session, 222, filmweb_id="second")

    assert crud.get_user(db_session, first.id, "second", 222).id == first.id
    assert crud.get_user(db_session, None, "second", 111).id == second.id
    assert crud.get_user(db_session, None, None, 111).id == first.id
    assert crud.get_user(db_session, None, None, None) is None


def test_get_user_destinations_channels_filters_by_user_and_handles_unknown_user(db_session):
    user = _user(db_session, 111)
    other = _user(db_session, 222)

    db_session.add_all(
        [
            models.DiscordGuilds(discord_guild_id=1, discord_channel_id=1001),
            models.DiscordGuilds(discord_guild_id=2, discord_channel_id=1002),
            models.DiscordDestinations(user_id=user.id, discord_guild_id=1),
            models.DiscordDestinations(user_id=other.id, discord_guild_id=2),
        ]
    )
    db_session.commit()

    assert crud.get_user_destinations_channels(db_session, user.id, None) == [1001]
    assert crud.get_user_destinations_channels(db_session, None, 222) == [1002]
    assert crud.get_user_destinations_channels(db_session, 999, None) == []
    assert crud.get_user_destinations_channels(db_session, None, 999) == []


def test_set_guild_updates_existing_channel(db_session):
    created = crud.set_guild(
        db_session,
        schemas.DiscordGuildsCreate(discord_guild_id=1, discord_channel_id=1001),
    )
    assert created.discord_channel_id == 1001

    updated = crud.set_guild(
        db_session,
        schemas.DiscordGuildsCreate(discord_guild_id=1, discord_channel_id=2002),
    )

    assert updated.discord_channel_id == 2002
    assert updated.id == created.id
    assert db_session.query(models.DiscordGuilds).count() == 1


def test_delete_guild_removes_connected_destinations(db_session):
    user = _user(db_session, 111)
    db_session.add(models.DiscordGuilds(discord_guild_id=1, discord_channel_id=1001))
    db_session.add(models.DiscordDestinations(user_id=user.id, discord_guild_id=1))
    db_session.commit()

    assert crud.delete_guild(db_session, 1) is not None
    assert db_session.query(models.DiscordGuilds).count() == 0
    assert db_session.query(models.DiscordDestinations).count() == 0
    assert crud.delete_guild(db_session, 1) is None


def test_create_or_update_user_watched_updates_flags_without_duplicating(db_session):
    _user(db_session, 111, filmweb_id="user")
    watched = schemas.FilmWebUserWatchedCreate(
        id_media=628,
        filmweb_id="user",
        media_type="film",
        title="Matrix",
        year=1999,
        rate=8,
    )

    first = crud.create_or_update_user_watched(db_session, watched)
    updated = crud.create_or_update_user_watched(
        db_session,
        watched.model_copy(update={"rate": 10, "favorite": True, "seen_in_cinema": True}),
    )

    assert updated.id_media == first.id_media
    assert db_session.query(models.FilmWebUserWatched).count() == 1
    assert updated.rate == 10
    assert updated.favorite is True
    assert updated.seen_in_cinema is True


def test_update_user_watched_cinema_returns_none_for_missing_record(db_session):
    assert (
        crud.update_user_watched_cinema(db_session, filmweb_id="user", id_media=628, seen_in_cinema=True)
        is None
    )


def test_upsert_user_watchlist_overwrites_missing_priority_and_date_with_none(db_session):
    _user(db_session, 111, filmweb_id="user")
    crud.upsert_user_watchlist(
        db_session,
        schemas.FilmWebUserWatchlistCreate(
            id_media=628,
            filmweb_id="user",
            media_type="film",
            priority=1,
            date=datetime.datetime(2024, 1, 1, 12, 0, 0),
        ),
    )

    # a partial update without priority/date currently resets both fields to None
    updated = crud.upsert_user_watchlist(
        db_session,
        schemas.FilmWebUserWatchlistCreate(id_media=628, filmweb_id="user", media_type="film"),
    )

    assert updated.priority is None
    assert updated.date is None
    assert db_session.query(models.FilmWebUserWatchlist).count() == 1


def test_upsert_media_tags_dedupes_by_type_and_name_without_external_id(db_session):
    first = crud.create_or_update_media(
        db_session,
        schemas.FilmWebMediaCreate(
            id=1,
            media_type="film",
            title="A",
            tags=[schemas.FilmWebTagBase(type="genre", name="Dramat")],
        ),
    )
    second = crud.create_or_update_media(
        db_session,
        schemas.FilmWebMediaCreate(
            id=2,
            media_type="film",
            title="B",
            tags=[schemas.FilmWebTagBase(type="genre", name="Dramat")],
        ),
    )

    assert db_session.query(models.FilmWebTag).count() == 1
    assert [tag.name for tag in first.tags] == ["Dramat"]
    assert [tag.name for tag in second.tags] == ["Dramat"]


def test_create_or_update_media_keeps_existing_tags_when_tags_are_omitted(db_session):
    crud.create_or_update_media(
        db_session,
        schemas.FilmWebMediaCreate(
            id=1,
            media_type="film",
            title="A",
            tags=[schemas.FilmWebTagBase(type="genre", name="Dramat")],
        ),
    )

    updated = crud.create_or_update_media(
        db_session,
        schemas.FilmWebMediaCreate(id=1, media_type="film", title="A2"),
    )

    assert updated.title == "A2"
    # current behaviour: an empty tag list does not clear previously attached tags
    assert [tag.name for tag in updated.tags] == ["Dramat"]


def test_delete_user_watched_all_respects_media_type_filter(db_session):
    _user(db_session, 111, filmweb_id="user")
    crud.create_or_update_user_watched(
        db_session,
        schemas.FilmWebUserWatchedCreate(id_media=1, filmweb_id="user", media_type="film"),
    )
    crud.create_or_update_user_watched(
        db_session,
        schemas.FilmWebUserWatchedCreate(id_media=2, filmweb_id="user", media_type="serial"),
    )

    assert crud.delete_user_watched_all(db_session, filmweb_id="user", media_type="film") is True
    remaining = db_session.query(models.FilmWebUserWatched).all()
    assert [(item.id_media, item.media.media_type) for item in remaining] == [(2, "serial")]


def test_delete_user_watched_all_returns_true_even_without_matches(db_session):
    _user(db_session, 111, filmweb_id="user")

    assert crud.delete_user_watched_all(db_session, filmweb_id="user") is True
    assert db_session.query(models.FilmWebUserWatched).count() == 0


def test_delete_filmweb_user_mapping_reports_missing_user_and_missing_mapping(db_session):
    assert crud.delete_filmweb_user_mapping(db_session, user_id=999, discord_id=None, filmweb_id=None) is False

    user = _user(db_session, 111)
    assert crud.delete_filmweb_user_mapping(db_session, user_id=user.id, discord_id=None, filmweb_id=None) is None

    db_session.add(models.FilmWebUserMapping(user_id=user.id, filmweb_id="user"))
    db_session.commit()

    assert crud.delete_filmweb_user_mapping(db_session, user_id=user.id, discord_id=None, filmweb_id=None) is True
