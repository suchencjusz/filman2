from datetime import datetime

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from filman_server.database.db import Base
from filman_server.database.models import (
    FilmWebMedia,
    FilmWebMediaTag,
    FilmWebTag,
    FilmWebUserMapping,
    FilmWebUserWatched,
    FilmWebUserWatchlist,
    User,
)


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    session_local = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    session: Session = session_local()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _create_user_mapping(session: Session, discord_id: int = 1001, filmweb_id: str = "fw_user_1") -> FilmWebUserMapping:
    user = User(discord_id=discord_id)
    session.add(user)
    session.flush()
    mapping = FilmWebUserMapping(user_id=user.id, filmweb_id=filmweb_id)
    session.add(mapping)
    session.flush()
    return mapping


def test_crud_and_relationships(db_session: Session):
    mapping = _create_user_mapping(db_session)

    media = FilmWebMedia(
        id=42,
        media_type="film",
        sub_type="feature",
        title="Incepcja",
        original_title="Inception",
        international_title="Inception",
        year=2010,
        duration=148,
        poster_url="https://example.com/poster.jpg",
        cover_url="https://example.com/cover.jpg",
        synopsis="A mind-bending thriller.",
        site_recommends=True,
        community_rate=8.3,
        community_votes=500000,
        want_to_see_count=120000,
        votes_distribution={"10": 150000, "9": 120000},
        critics_rate=7.9,
        critics_votes=120,
        metadata_updated_at=datetime(2026, 11, 29, 12, 0, 0),
    )
    tag_genre = FilmWebTag(type="genre", external_id=12, name="Sci-Fi")
    tag_country = FilmWebTag(type="country", external_id=53, name="USA")
    db_session.add_all([media, tag_genre, tag_country])
    db_session.flush()

    db_session.add_all(
        [
            FilmWebMediaTag(media_id=media.id, tag_id=tag_genre.id),
            FilmWebMediaTag(media_id=media.id, tag_id=tag_country.id),
        ]
    )

    watched = FilmWebUserWatched(
        id_media=media.id,
        filmweb_id=mapping.filmweb_id,
        date=datetime(2026, 11, 20, 20, 30, 0),
        rate=9,
        comment="Świetny film!",
        favorite=True,
    )
    watchlist = FilmWebUserWatchlist(
        id_media=media.id,
        filmweb_id=mapping.filmweb_id,
        priority=1,
        date=datetime(2026, 11, 1, 10, 0, 0),
    )
    db_session.add_all([watched, watchlist])
    db_session.commit()

    fetched_media = db_session.get(FilmWebMedia, 42)
    assert fetched_media is not None
    assert fetched_media.title == "Incepcja"
    assert fetched_media.site_recommends is True
    assert {t.name for t in fetched_media.tags} == {"Sci-Fi", "USA"}
    assert len(fetched_media.watched_by) == 1
    assert fetched_media.watched_by[0].rate == 9
    assert fetched_media.watched_by[0].comment == "Świetny film!"
    assert len(fetched_media.watchlisted_by) == 1
    assert fetched_media.watchlisted_by[0].priority == 1

    db_session.refresh(mapping)
    assert len(mapping.watched) == 1
    assert mapping.watched[0].media.id == 42
    assert len(mapping.watchlist) == 1
    assert mapping.watchlist[0].media.id == 42


def test_tag_uniqueness_and_cross_type_external_id(db_session: Session):
    t1 = FilmWebTag(type="genre", external_id=10, name="Drama")
    t2 = FilmWebTag(type="country", external_id=10, name="Poland")
    db_session.add_all([t1, t2])
    db_session.commit()

    assert t1.id != t2.id

    duplicate = FilmWebTag(type="genre", external_id=10, name="Drama Duplicate")
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_votes_distribution_json_roundtrip(db_session: Session):
    distribution = {"1": 10, "5": 250, "10": 1200}
    media = FilmWebMedia(
        id=99,
        media_type="serial",
        title="Dark",
        year=2017,
        end_year=2020,
        episodes_count=26,
        seasons_count=3,
        votes_distribution=distribution,
    )
    db_session.add(media)
    db_session.commit()
    db_session.expire_all()

    loaded = db_session.get(FilmWebMedia, 99)
    assert loaded is not None
    assert loaded.votes_distribution == distribution
    assert loaded.end_year == 2020
    assert loaded.episodes_count == 26
    assert loaded.seasons_count == 3


def test_on_delete_cascade_media_and_user_mapping(db_session: Session):
    mapping = _create_user_mapping(db_session, discord_id=2001, filmweb_id="fw_cascade_1")
    media = FilmWebMedia(id=501, media_type="film", title="Matrix", year=1999)
    tag = FilmWebTag(type="genre", external_id=7, name="Action")
    db_session.add_all([media, tag])
    db_session.flush()

    db_session.add(FilmWebMediaTag(media_id=media.id, tag_id=tag.id))
    db_session.add(FilmWebUserWatched(id_media=media.id, filmweb_id=mapping.filmweb_id, rate=10))
    db_session.add(FilmWebUserWatchlist(id_media=media.id, filmweb_id=mapping.filmweb_id, priority=2))
    db_session.commit()

    # Delete media via SQL to verify DB-level ON DELETE CASCADE
    db_session.execute(text("DELETE FROM filmweb_media WHERE id = :id"), {"id": 501})
    db_session.commit()

    assert db_session.query(FilmWebMediaTag).count() == 0
    assert db_session.query(FilmWebUserWatched).count() == 0
    assert db_session.query(FilmWebUserWatchlist).count() == 0
    assert db_session.query(FilmWebTag).count() == 1

    # Re-add media and test cascade when FilmWebUserMapping is deleted
    media2 = FilmWebMedia(id=502, media_type="film", title="Arrival", year=2016)
    db_session.add(media2)
    db_session.flush()
    db_session.add(FilmWebUserWatched(id_media=media2.id, filmweb_id=mapping.filmweb_id, rate=8))
    db_session.add(FilmWebUserWatchlist(id_media=media2.id, filmweb_id=mapping.filmweb_id, priority=1))
    db_session.commit()

    db_session.execute(
        text("DELETE FROM filmweb_user_mapping WHERE filmweb_id = :fw_id"),
        {"fw_id": mapping.filmweb_id},
    )
    db_session.commit()

    assert db_session.query(FilmWebUserWatched).count() == 0
    assert db_session.query(FilmWebUserWatchlist).count() == 0
    assert db_session.get(FilmWebMedia, 502) is not None


def test_migration_insert_select_preserves_legacy_data(db_session: Session):
    _create_user_mapping(db_session, discord_id=3001, filmweb_id="fw_mig_user")
    db_session.commit()

    # Create legacy tables
    db_session.execute(
        text(
            """
            CREATE TABLE filmweb_movies (
                id INTEGER PRIMARY KEY,
                title VARCHAR(128),
                year SMALLINT,
                poster_url VARCHAR(128),
                community_rate FLOAT,
                critics_rate FLOAT
            )
            """
        )
    )
    db_session.execute(
        text(
            """
            CREATE TABLE filmweb_series (
                id INTEGER PRIMARY KEY,
                title VARCHAR(128),
                year SMALLINT,
                other_year SMALLINT,
                poster_url VARCHAR(128),
                community_rate FLOAT,
                critics_rate FLOAT
            )
            """
        )
    )
    db_session.execute(
        text(
            """
            CREATE TABLE filmweb_user_watched_movies (
                id_media INTEGER,
                filmweb_id VARCHAR(128),
                date DATETIME,
                rate SMALLINT,
                comment VARCHAR(1024),
                favorite BOOLEAN,
                PRIMARY KEY (id_media, filmweb_id)
            )
            """
        )
    )
    db_session.execute(
        text(
            """
            CREATE TABLE filmweb_user_watched_series (
                id_media INTEGER,
                filmweb_id VARCHAR(128),
                date DATETIME,
                rate SMALLINT,
                comment VARCHAR(1024),
                favorite BOOLEAN,
                PRIMARY KEY (id_media, filmweb_id)
            )
            """
        )
    )

    # Insert sample legacy rows (including overlapping ID 100 to test NOT EXISTS guard)
    db_session.execute(
        text(
            """
            INSERT INTO filmweb_movies (id, title, year, poster_url, community_rate, critics_rate)
            VALUES
                (100, 'Stary Film', 1995, '/p/100.jpg', 7.5, 8.1),
                (101, 'Inny Film', 2005, '/p/101.jpg', 6.8, NULL)
            """
        )
    )
    db_session.execute(
        text(
            """
            INSERT INTO filmweb_series (id, title, year, other_year, poster_url, community_rate, critics_rate)
            VALUES
                (100, 'Duplikat Serial', 2010, 2015, '/p/dup.jpg', 5.0, 5.0),
                (200, 'Dobry Serial', 2018, 2022, '/p/200.jpg', 8.4, 8.7)
            """
        )
    )
    db_session.execute(
        text(
            """
            INSERT INTO filmweb_user_watched_movies (id_media, filmweb_id, date, rate, comment, favorite)
            VALUES (100, 'fw_mig_user', '2025-05-01 18:00:00', 8, 'Klasyk', 1)
            """
        )
    )
    db_session.execute(
        text(
            """
            INSERT INTO filmweb_user_watched_series (id_media, filmweb_id, date, rate, comment, favorite)
            VALUES
                (100, 'fw_mig_user', '2025-05-02 18:00:00', 3, 'Duplikat', 0),
                (200, 'fw_mig_user', '2025-06-10 21:15:00', 9, 'Świetny serial', 1)
            """
        )
    )
    db_session.commit()

    # Execute migration SQL statements
    db_session.execute(
        text(
            """
            INSERT INTO filmweb_media (
                id, media_type, title, year, poster_url, community_rate, critics_rate, site_recommends, metadata_updated_at
            )
            SELECT
                id, 'film', title, year, poster_url, community_rate, critics_rate, 0, NULL
            FROM filmweb_movies
            """
        )
    )
    db_session.execute(
        text(
            """
            INSERT INTO filmweb_media (
                id, media_type, title, year, end_year, poster_url, community_rate, critics_rate, site_recommends, metadata_updated_at
            )
            SELECT
                id, 'serial', title, year, other_year, poster_url, community_rate, critics_rate, 0, NULL
            FROM filmweb_series s
            WHERE NOT EXISTS (SELECT 1 FROM filmweb_media m WHERE m.id = s.id)
            """
        )
    )
    db_session.execute(
        text(
            """
            INSERT INTO filmweb_user_watched (id_media, filmweb_id, date, rate, comment, favorite)
            SELECT id_media, filmweb_id, date, rate, comment, favorite
            FROM filmweb_user_watched_movies
            """
        )
    )
    db_session.execute(
        text(
            """
            INSERT INTO filmweb_user_watched (id_media, filmweb_id, date, rate, comment, favorite)
            SELECT id_media, filmweb_id, date, rate, comment, favorite
            FROM filmweb_user_watched_series s
            WHERE NOT EXISTS (
                SELECT 1 FROM filmweb_user_watched w
                WHERE w.id_media = s.id_media AND w.filmweb_id = s.filmweb_id
            )
            """
        )
    )
    db_session.commit()

    # Verify migrated data
    film_100 = db_session.get(FilmWebMedia, 100)
    assert film_100 is not None
    assert film_100.media_type == "film"
    assert film_100.title == "Stary Film"
    assert film_100.year == 1995
    assert film_100.end_year is None
    assert film_100.poster_url == "/p/100.jpg"
    assert film_100.community_rate == 7.5
    assert film_100.critics_rate == 8.1
    assert film_100.site_recommends is False
    assert film_100.metadata_updated_at is None

    film_101 = db_session.get(FilmWebMedia, 101)
    assert film_101 is not None
    assert film_101.media_type == "film"
    assert film_101.critics_rate is None

    serial_200 = db_session.get(FilmWebMedia, 200)
    assert serial_200 is not None
    assert serial_200.media_type == "serial"
    assert serial_200.title == "Dobry Serial"
    assert serial_200.year == 2018
    assert serial_200.end_year == 2022
    assert serial_200.community_rate == 8.4
    assert serial_200.critics_rate == 8.7

    watched_100 = db_session.get(FilmWebUserWatched, (100, "fw_mig_user"))
    assert watched_100 is not None
    assert watched_100.rate == 8
    assert watched_100.comment == "Klasyk"
    assert watched_100.favorite is True
    assert watched_100.date == datetime(2025, 5, 1, 18, 0, 0)

    watched_200 = db_session.get(FilmWebUserWatched, (200, "fw_mig_user"))
    assert watched_200 is not None
    assert watched_200.rate == 9
    assert watched_200.comment == "Świetny serial"
    assert watched_200.favorite is True
    assert watched_200.date == datetime(2025, 6, 10, 21, 15, 0)
