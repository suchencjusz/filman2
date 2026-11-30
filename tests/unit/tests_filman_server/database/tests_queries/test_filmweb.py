import datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import filman_server.database.crud as crud
import filman_server.database.models as models
import filman_server.database.schemas as schemas


@pytest.fixture(scope="module")
def test_db():
    engine = create_engine("sqlite:///:memory:")
    models.Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    # Create users
    user1 = models.User(id=1, discord_id=123456789)
    user2 = models.User(id=2, discord_id=987654321)
    user3 = models.User(id=3, discord_id=777777777)
    user4 = models.User(id=4, discord_id=888888888)
    session.add_all([user1, user2, user3, user4])
    session.commit()

    # Create filmweb media (film & serial)
    filmweb_movie1 = models.FilmWebMedia(
        id=628,
        media_type="film",
        title="Matrix",
        year=1999,
        poster_url="https://fwcdn.pl/fpo/06/28/628/7685907_1.10.webp",
        community_rate=7.7,
    )
    filmweb_series1 = models.FilmWebMedia(
        id=430668,
        media_type="serial",
        title="Breaking Bad",
        year=2008,
        end_year=2013,
        poster_url="https://fwcdn.pl/fpo/06/68/430668/7730445_2.10.webp",
        community_rate=8.8,
    )
    session.add_all([filmweb_movie1, filmweb_series1])
    session.commit()

    # Create filmweb mappings
    filmweb_mapping1 = models.FilmWebUserMapping(id=1, user_id=user2.id, filmweb_id="filmweb123")
    filmweb_mapping2 = models.FilmWebUserMapping(id=2, user_id=user3.id, filmweb_id="kanye_west")
    session.add_all([filmweb_mapping1, filmweb_mapping2])
    session.commit()

    yield session

    session.close()
    models.Base.metadata.drop_all(engine)


#
# FILMWEB MEDIA & TAGS
#


def test_get_media_by_id(test_db):
    movie = crud.get_media_by_id(test_db, 628)
    assert movie is not None
    assert movie.id == 628
    assert movie.media_type == "film"
    assert movie.title == "Matrix"
    assert movie.year == 1999

    series = crud.get_media_by_id(test_db, 430668)
    assert series is not None
    assert series.id == 430668
    assert series.media_type == "serial"
    assert series.title == "Breaking Bad"
    assert series.end_year == 2013

    assert crud.get_media_by_id(test_db, 999999) is None


def test_get_all_media_with_filter(test_db):
    all_media = crud.get_all_media(test_db)
    assert len(all_media) >= 2

    films = crud.get_all_media(test_db, media_type="film")
    assert all(m.media_type == "film" for m in films)
    assert any(m.id == 628 for m in films)

    serials = crud.get_all_media(test_db, media_type="serial")
    assert all(m.media_type == "serial" for m in serials)
    assert any(m.id == 430668 for m in serials)


def test_create_or_update_media_with_tags(test_db):
    media_in = schemas.FilmWebMediaCreate(
        id=1001,
        media_type="film",
        sub_type="film",
        title="Inception",
        original_title="Inception",
        year=2010,
        duration=148,
        community_rate=8.3,
        community_votes=500000,
        site_recommends=True,
        tags=[
            schemas.FilmWebTagBase(type="genre", external_id=10, name="Sci-Fi"),
            schemas.FilmWebTagBase(type="country", external_id=53, name="USA"),
        ],
    )
    created = crud.create_or_update_media(test_db, media_in)
    assert created.id == 1001
    assert created.title == "Inception"
    assert created.site_recommends is True
    assert len(created.tags) == 2

    # Update same media and upsert tag name by (type, external_id)
    media_update = schemas.FilmWebMediaCreate(
        id=1001,
        media_type="film",
        title="Inception (Updated)",
        year=2010,
        community_rate=8.5,
        tags=[
            schemas.FilmWebTagBase(type="genre", external_id=10, name="Science Fiction"),
        ],
    )
    updated = crud.create_or_update_media(test_db, media_update)
    assert updated.title == "Inception (Updated)"
    assert updated.community_rate == 8.5
    assert len(updated.tags) == 1
    assert updated.tags[0].name == "Science Fiction"


#
# FILMWEB USER MAPPING
#


def test_filmweb_user_mapping_crud(test_db):
    mapping = crud.get_filmweb_user_mapping(test_db, user_id=2, filmweb_id=None, discord_id=None)
    assert mapping is not None
    assert mapping.filmweb_id == "filmweb123"

    # Set mapping for user 1
    created = crud.set_filmweb_user_mapping(
        test_db,
        schemas.FilmWebUserMappingCreate(user_id=1, filmweb_id="new_user_fw"),
    )
    assert created is not None
    assert created.filmweb_id == "new_user_fw"

    # Update mapping for user 1
    updated = crud.set_filmweb_user_mapping(
        test_db,
        schemas.FilmWebUserMappingCreate(user_id=1, filmweb_id="updated_user_fw"),
    )
    assert updated is not None
    assert updated.filmweb_id == "updated_user_fw"

    assert crud.delete_filmweb_user_mapping(test_db, user_id=1, discord_id=None, filmweb_id=None) is True
    assert crud.get_filmweb_user_mapping(test_db, user_id=1, filmweb_id=None, discord_id=None) is None


#
# FILMWEB USER WATCHED
#


def test_create_or_update_user_watched_existing_and_missing_media(test_db):
    # Existing film
    w1 = crud.create_or_update_user_watched(
        test_db,
        schemas.FilmWebUserWatchedCreate(
            id_media=628,
            filmweb_id="filmweb123",
            media_type="film",
            date=datetime.datetime(2024, 1, 1, 12, 0, 0),
            rate=9,
            comment="Classic",
            favorite=True,
        ),
    )
    assert w1.id_media == 628
    assert w1.rate == 9

    # Missing media -> should create base FilmWebMedia with metadata_updated_at=None
    w2 = crud.create_or_update_user_watched(
        test_db,
        schemas.FilmWebUserWatchedCreate(
            id_media=777001,
            filmweb_id="filmweb123",
            media_type="serial",
            title="New Show",
            year=2022,
            date=datetime.datetime(2024, 2, 1, 12, 0, 0),
            rate=8,
            comment="Great",
            favorite=False,
        ),
    )
    assert w2.id_media == 777001
    base_media = crud.get_media_by_id(test_db, 777001)
    assert base_media is not None
    assert base_media.media_type == "serial"
    assert base_media.title == "New Show"
    assert base_media.metadata_updated_at is None

    # Update existing watched item
    w1_updated = crud.create_or_update_user_watched(
        test_db,
        schemas.FilmWebUserWatchedCreate(
            id_media=628,
            filmweb_id="filmweb123",
            media_type="film",
            date=datetime.datetime(2024, 1, 2, 12, 0, 0),
            rate=10,
            comment="Masterpiece",
            favorite=True,
        ),
    )
    assert w1_updated.rate == 10
    assert w1_updated.comment == "Masterpiece"


def test_get_user_watched_filters_and_identifiers(test_db):
    all_user = crud.get_user_watched(test_db, user_id=2)
    assert all_user is not None
    assert len(all_user) == 2

    films = crud.get_user_watched(test_db, discord_id=987654321, media_type="film")
    assert films is not None
    assert len(films) == 1
    assert films[0].id_media == 628

    serials = crud.get_user_watched(test_db, filmweb_id="filmweb123", media_type="serial")
    assert serials is not None
    assert len(serials) == 1
    assert serials[0].id_media == 777001

    item = crud.get_user_watched_item(test_db, filmweb_id="filmweb123", id_media=628)
    assert item is not None
    assert item.rate == 10

    assert crud.get_user_watched(test_db, filmweb_id="nonexistent_user") is None


def test_get_watched_all_and_deletes(test_db):
    assert len(crud.get_watched_all(test_db)) >= 2
    assert all(w.media.media_type == "film" for w in crud.get_watched_all(test_db, media_type="film"))

    assert crud.delete_user_watched_by_id(test_db, filmweb_id="filmweb123", id_media=628) is True
    assert crud.get_user_watched_item(test_db, filmweb_id="filmweb123", id_media=628) is None

    assert crud.delete_user_watched_all(test_db, filmweb_id="filmweb123") is True
    assert crud.get_user_watched(test_db, filmweb_id="filmweb123") == []


#
# FILMWEB USER WATCHLIST
#


def test_user_watchlist_crud(test_db):
    item = crud.upsert_user_watchlist(
        test_db,
        schemas.FilmWebUserWatchlistCreate(
            id_media=888001,
            filmweb_id="kanye_west",
            media_type="film",
            title="Watchlist Movie",
            year=2025,
            priority=1,
            date=datetime.datetime(2024, 3, 1, 10, 0, 0),
        ),
    )
    assert item.id_media == 888001
    assert item.priority == 1

    # Update priority
    updated = crud.upsert_user_watchlist(
        test_db,
        schemas.FilmWebUserWatchlistCreate(
            id_media=888001,
            filmweb_id="kanye_west",
            media_type="film",
            priority=5,
            date=datetime.datetime(2024, 3, 2, 10, 0, 0),
        ),
    )
    assert updated.priority == 5

    watchlist = crud.get_user_watchlist(test_db, filmweb_id="kanye_west", media_type="film")
    assert watchlist is not None
    assert len(watchlist) == 1
    assert watchlist[0].id_media == 888001

    assert crud.delete_user_watchlist_item(test_db, filmweb_id="kanye_west", id_media=888001) is True
    assert crud.get_user_watchlist(test_db, filmweb_id="kanye_west") == []
