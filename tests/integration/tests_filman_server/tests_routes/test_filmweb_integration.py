from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from freezegun import freeze_time
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from filman_server.database import models
from filman_server.database.db import Base, get_db
from filman_server.main import app

SQLALCHEMY_DATABASE_URL = "sqlite:///./test.db"
engine = create_engine(SQLALCHEMY_DATABASE_URL)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def override_get_db():
    try:
        db = TestingSessionLocal()
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db

models.Base.metadata.create_all(bind=engine)

client = TestClient(app)


@pytest.fixture(scope="module")
def test_client():
    yield client


@pytest.fixture(autouse=True)
def clear_database():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _create_user_with_mapping(test_client: TestClient, discord_id: int, filmweb_id: str) -> int:
    user_resp = test_client.post("/users/create", json={"discord_id": discord_id})
    assert user_resp.status_code == 200
    user_id = user_resp.json()["id"]

    with patch("filman_server.routes.filmweb._fetch_filmweb_user_id", return_value=12345):
        map_resp = test_client.post(
            "/filmweb/user/mapping/set",
            json={"user_id": user_id, "filmweb_id": filmweb_id},
        )
    assert map_resp.status_code == 200
    return user_id


def test_media_upsert_and_get(test_client: TestClient):
    series_payload = {
        "id": 430668,
        "media_type": "serial",
        "title": "Breaking Bad",
        "year": 2008,
        "end_year": 2013,
        "poster_url": "https://fwcdn.pl/fpo/06/28/628/7685907_1.10.webp",
        "community_rate": 9.0,
        "critics_rate": 9.0,
        "tags": [{"type": "genre", "external_id": 5, "name": "Dramat"}],
    }
    movie_payload = {
        "id": 628,
        "media_type": "film",
        "title": "Matrix",
        "year": 1999,
        "poster_url": "https://fwcdn.pl/fpo/06/28/628/7685907_1.10.webp",
        "community_rate": 7.6,
        "critics_rate": 8.0,
    }

    r1 = test_client.post("/filmweb/media", json=series_payload)
    assert r1.status_code == 200
    assert r1.json()["id"] == 430668
    assert r1.json()["media_type"] == "serial"
    assert len(r1.json()["tags"]) == 1

    r2 = test_client.post("/filmweb/media", json=movie_payload)
    assert r2.status_code == 200
    assert r2.json()["id"] == 628
    assert r2.json()["media_type"] == "film"

    get_one = test_client.get("/filmweb/media/430668")
    assert get_one.status_code == 200
    assert get_one.json()["end_year"] == 2013

    assert test_client.get("/filmweb/media/999999").status_code == 404

    all_media = test_client.get("/filmweb/media")
    assert all_media.status_code == 200
    assert len(all_media.json()) == 2

    films_only = test_client.get("/filmweb/media", params={"media_type": "film"})
    assert films_only.status_code == 200
    assert [m["id"] for m in films_only.json()] == [628]


def test_watched_endpoints(test_client: TestClient):
    user_id = _create_user_with_mapping(test_client, 123456789, "user_fw_1")

    # Missing query params on /filmweb/watched
    assert test_client.get("/filmweb/watched").status_code == 400

    # Add watched movie (base media created automatically)
    watched_movie = {
        "id_media": 628,
        "filmweb_id": "user_fw_1",
        "media_type": "film",
        "title": "Matrix",
        "year": 1999,
        "date": "2024-01-01T12:00:00",
        "rate": 9,
        "comment": "Awesome",
        "favorite": True,
    }
    resp = test_client.post("/filmweb/watched", json=watched_movie)
    assert resp.status_code == 200
    assert resp.json()["media"]["id"] == 628
    assert resp.json()["media"]["media_type"] == "film"

    # Add watched series
    watched_series = {
        "id_media": 430668,
        "filmweb_id": "user_fw_1",
        "media_type": "serial",
        "title": "Breaking Bad",
        "year": 2008,
        "end_year": 2013,
        "date": "2024-01-02T12:00:00",
        "rate": 10,
        "comment": "GOAT",
        "favorite": True,
    }
    resp2 = test_client.post("/filmweb/watched", json=watched_series)
    assert resp2.status_code == 200
    assert resp2.json()["media"]["media_type"] == "serial"

    # Get by user_id & media_type filter
    by_user = test_client.get("/filmweb/watched", params={"user_id": user_id})
    assert by_user.status_code == 200
    assert len(by_user.json()) == 2

    films = test_client.get("/filmweb/watched/user_fw_1", params={"media_type": "film"})
    assert films.status_code == 200
    assert len(films.json()) == 1
    assert films.json()[0]["id_media"] == 628

    # Get single item
    single = test_client.get("/filmweb/watched/user_fw_1/628")
    assert single.status_code == 200
    assert single.json()["rate"] == 9
    assert single.json()["seen_in_cinema"] is False

    # Patch seen_in_cinema
    patch_resp = test_client.patch("/filmweb/watched/user_fw_1/628", json={"seen_in_cinema": True})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["seen_in_cinema"] is True
    assert test_client.patch("/filmweb/watched/user_fw_1/999999", json={"seen_in_cinema": True}).status_code == 404

    # Export
    export = test_client.get("/filmweb/user/watched/export", params={"filmweb_id": "user_fw_1"})
    assert export.status_code == 200
    export_data = export.json()
    assert export_data["total_movies"] == 1
    assert export_data["total_series"] == 1

    # Delete single and delete all
    assert test_client.delete("/filmweb/watched/user_fw_1/628").status_code == 200
    assert test_client.get("/filmweb/watched/user_fw_1/628").status_code == 404
    assert test_client.delete("/filmweb/watched/user_fw_1").status_code == 200
    assert test_client.get("/filmweb/watched/user_fw_1").json() == []


def test_watchlist_endpoints(test_client: TestClient):
    _create_user_with_mapping(test_client, 987654321, "user_fw_2")

    item = {
        "id_media": 5001,
        "filmweb_id": "user_fw_2",
        "media_type": "film",
        "title": "Dune",
        "year": 2021,
        "priority": 1,
        "date": "2024-05-01T10:00:00",
    }
    post_resp = test_client.post("/filmweb/watchlist", json=item)
    assert post_resp.status_code == 200
    assert post_resp.json()["media"]["id"] == 5001
    assert post_resp.json()["priority"] == 1

    get_resp = test_client.get("/filmweb/watchlist/user_fw_2", params={"media_type": "film"})
    assert get_resp.status_code == 200
    assert len(get_resp.json()) == 1

    del_resp = test_client.delete("/filmweb/watchlist/user_fw_2/5001")
    assert del_resp.status_code == 200
    assert test_client.get("/filmweb/watchlist/user_fw_2").json() == []


def test_watched_stale_rotation_endpoint(test_client: TestClient):
    _create_user_with_mapping(test_client, 112233445, "user_fw_stale")

    with freeze_time("2026-01-01 10:00:00"):
        assert (
            test_client.post(
                "/filmweb/watched",
                json={
                    "id_media": 628,
                    "filmweb_id": "user_fw_stale",
                    "media_type": "film",
                    "title": "Matrix",
                    "rate": 9,
                    "comment": "Stary komentarz",
                },
            ).status_code
            == 200
        )
    with freeze_time("2026-01-01 11:00:00"):
        assert (
            test_client.post(
                "/filmweb/watched",
                json={
                    "id_media": 629,
                    "filmweb_id": "user_fw_stale",
                    "media_type": "film",
                    "title": "Dune",
                    "rate": 8,
                },
            ).status_code
            == 200
        )
    with freeze_time("2026-01-01 12:00:00"):
        assert (
            test_client.post(
                "/filmweb/watched",
                json={
                    "id_media": 430668,
                    "filmweb_id": "user_fw_stale",
                    "media_type": "serial",
                    "title": "Breaking Bad",
                    "rate": 10,
                },
            ).status_code
            == 200
        )

    # Oldest refresh first, media type filtered
    films = test_client.get(
        "/filmweb/user/watched/stale", params={"filmweb_id": "user_fw_stale", "media_type": "film"}
    )
    assert films.status_code == 200
    assert films.json() == [628, 629]

    limited = test_client.get(
        "/filmweb/user/watched/stale",
        params={"filmweb_id": "user_fw_stale", "media_type": "film", "limit": 1},
    )
    assert limited.json() == [628]

    serials = test_client.get(
        "/filmweb/user/watched/stale", params={"filmweb_id": "user_fw_stale", "media_type": "serial"}
    )
    assert serials.json() == [430668]

    # Refresh the oldest entry -> it rotates to the end of the queue
    with freeze_time("2026-01-01 13:00:00"):
        assert (
            test_client.post(
                "/filmweb/watched",
                json={
                    "id_media": 628,
                    "filmweb_id": "user_fw_stale",
                    "media_type": "film",
                    "title": "Matrix",
                    "rate": 10,
                    "comment": None,
                },
            ).status_code
            == 200
        )

    rotated = test_client.get(
        "/filmweb/user/watched/stale", params={"filmweb_id": "user_fw_stale", "media_type": "film"}
    )
    assert rotated.json() == [629, 628]

    refreshed = test_client.get("/filmweb/watched/user_fw_stale/628")
    assert refreshed.json()["rate"] == 10
    assert refreshed.json()["comment"] is None


def test_export_includes_full_metadata_tags_and_watchlist(test_client: TestClient):
    _create_user_with_mapping(test_client, 556677889, "user_fw_export")

    media_payload = {
        "id": 777001,
        "media_type": "film",
        "title": "Metadane Export",
        "original_title": "Metadata Export",
        "year": 2022,
        "end_year": None,
        "duration": 123,
        "poster_url": "/00/77/70/1_1.$.jpg",
        "synopsis": "Opis fabuły do eksportu.",
        "community_rate": 7.4,
        "community_votes": 1000,
        "critics_rate": 7.9,
        "critics_votes": 50,
        "tags": [
            {"type": "actor", "external_id": 11, "name": "Aktor Export"},
            {"type": "director", "external_id": 12, "name": "Reżyser Export"},
            {"type": "genre", "external_id": 13, "name": "Dramat"},
            {"type": "country", "external_id": 14, "name": "Polska"},
            {"type": "award", "external_id": 15, "name": "Oscar"},
        ],
    }
    assert test_client.post("/filmweb/media", json=media_payload).status_code == 200

    watched_payload = {
        "id_media": 777001,
        "filmweb_id": "user_fw_export",
        "media_type": "film",
        "title": "Metadane Export",
        "date": "2026-01-10T20:00:00",
        "rate": 9,
        "comment": "Bardzo dobry",
        "favorite": True,
        "seen_in_cinema": True,
    }
    assert test_client.post("/filmweb/watched", json=watched_payload).status_code == 200

    watchlist_payload = {
        "id_media": 777002,
        "filmweb_id": "user_fw_export",
        "media_type": "film",
        "title": "Na Później",
        "year": 2025,
        "priority": 1,
        "date": "2026-02-01T10:00:00",
    }
    assert test_client.post("/filmweb/watchlist", json=watchlist_payload).status_code == 200

    export = test_client.get(
        "/filmweb/user/watched/export", params={"filmweb_id": "user_fw_export"}
    )
    assert export.status_code == 200
    data = export.json()

    assert data["total_movies"] == 1
    assert data["total_series"] == 0
    assert data["total_watchlist"] == 1
    assert len(data["items"]) == 1

    movie = data["movies"][0]
    assert movie["original_title"] == "Metadata Export"
    assert movie["synopsis"] == "Opis fabuły do eksportu."
    assert movie["duration"] == 123
    assert movie["community_votes"] == 1000
    assert movie["critics_votes"] == 50
    assert movie["seen_in_cinema"] is True
    assert movie["tags"]["actors"] == ["Aktor Export"]
    assert movie["tags"]["directors"] == ["Reżyser Export"]
    assert movie["tags"]["genres"] == ["Dramat"]
    assert movie["tags"]["countries"] == ["Polska"]
    assert movie["tags"]["awards"] == ["Oscar"]
    assert movie["user_comment"] == "Bardzo dobry"

    assert data["watchlist"][0]["title"] == "Na Później"
    assert data["watchlist"][0]["priority"] == 1



def test_watchlist_sync_removes_titles_deleted_on_filmweb(test_client: TestClient):
    _create_user_with_mapping(test_client, 667788990, "user_fw_watchlist_sync")

    for media_id, title in ((910001, "Zostaje"), (910002, "Znika")):
        assert (
            test_client.post(
                "/filmweb/watchlist",
                json={
                    "id_media": media_id,
                    "filmweb_id": "user_fw_watchlist_sync",
                    "media_type": "film",
                    "title": title,
                    "year": 2024,
                },
            ).status_code
            == 200
        )

    sync_resp = test_client.post(
        "/filmweb/watchlist/sync",
        json={
            "filmweb_id": "user_fw_watchlist_sync",
            "media_type": "film",
            "media_ids": [910001, 910003],
        },
    )
    assert sync_resp.status_code == 200
    assert sync_resp.json() == 2

    after_sync = test_client.get("/filmweb/watchlist/user_fw_watchlist_sync", params={"media_type": "film"})
    assert after_sync.status_code == 200
    assert {item["id_media"] for item in after_sync.json()} == {910001, 910003}

    suspicious_empty = test_client.post(
        "/filmweb/watchlist/sync",
        json={"filmweb_id": "user_fw_watchlist_sync", "media_type": "film", "media_ids": []},
    )
    assert suspicious_empty.status_code == 200
    assert suspicious_empty.json() == 0
    assert {item["id_media"] for item in test_client.get("/filmweb/watchlist/user_fw_watchlist_sync").json()} == {
        910001,
        910003,
    }

    clear_resp = test_client.post(
        "/filmweb/watchlist/sync",
        json={
            "filmweb_id": "user_fw_watchlist_sync",
            "media_type": "film",
            "media_ids": [],
            "allow_empty": True,
        },
    )
    assert clear_resp.status_code == 200
    assert test_client.get("/filmweb/watchlist/user_fw_watchlist_sync").json() == []



@pytest.mark.parametrize(
    "filmweb_id,discord_id,entity",
    [
        ("sucheta348", 771122334, 10099866),
        ("tirstus", 771122335, 10099867),
    ],
)
def test_watchlist_sync_for_real_usernames_persists_entries_and_tasks(
    test_client: TestClient,
    filmweb_id: str,
    discord_id: int,
    entity: int,
):
    _create_user_with_mapping(test_client, discord_id, filmweb_id)

    response = test_client.post(
        "/filmweb/watchlist/sync",
        json={
            "filmweb_id": filmweb_id,
            "media_type": "film",
            "media_ids": [entity],
            "items": [
                {
                    "id_media": entity,
                    "priority": 2,
                    "date": "2026-11-29T12:00:00",
                }
            ],
        },
    )
    assert response.status_code == 200
    assert response.json() == 1

    watchlist = test_client.get(f"/filmweb/watchlist/{filmweb_id}", params={"media_type": "film"})
    assert watchlist.status_code == 200
    assert len(watchlist.json()) == 1
    assert watchlist.json()[0]["id_media"] == entity
    assert watchlist.json()[0]["priority"] == 2

    tasks = test_client.get("/tasks/summary").json()
    assert tasks["by_type"]["scrap_filmweb_movie"] >= 1



def test_watchlist_sync_type_isolation_keeps_movies_when_syncing_series(test_client: TestClient):
    _create_user_with_mapping(test_client, 889900111, "user_fw_type_isolation")

    assert (
        test_client.post(
            "/filmweb/watchlist/sync",
            json={
                "filmweb_id": "user_fw_type_isolation",
                "media_type": "film",
                "media_ids": [920001],
            },
        ).status_code
        == 200
    )
    assert (
        test_client.post(
            "/filmweb/watchlist/sync",
            json={
                "filmweb_id": "user_fw_type_isolation",
                "media_type": "serial",
                "media_ids": [920002],
            },
        ).status_code
        == 200
    )

    films = test_client.get("/filmweb/watchlist/user_fw_type_isolation", params={"media_type": "film"})
    series = test_client.get("/filmweb/watchlist/user_fw_type_isolation", params={"media_type": "serial"})
    assert [item["id_media"] for item in films.json()] == [920001]
    assert [item["id_media"] for item in series.json()] == [920002]


def test_watched_upsert_queues_metadata_immediately(test_client: TestClient):
    _create_user_with_mapping(test_client, 889900112, "user_fw_immediate_queue")

    response = test_client.post(
        "/filmweb/watched",
        json={
            "id_media": 991122334,
            "filmweb_id": "user_fw_immediate_queue",
            "media_type": "film",
            "title": "Media #991122334",
            "date": "2026-01-10T20:00:00",
            "rate": 8,
        },
    )
    assert response.status_code == 200

    tasks = test_client.get("/tasks/summary").json()
    assert tasks["by_type"]["scrap_filmweb_movie"] >= 1


def test_reset_metadata_ttl_queues_tracked_titles(test_client: TestClient):
    _create_user_with_mapping(test_client, 889900113, "user_fw_ttl_reset")

    test_client.post(
        "/filmweb/media",
        json={
            "id": 991122335,
            "media_type": "film",
            "title": "Z Metadanymi",
            "year": 2020,
            "poster_url": "/poster.jpg",
            "metadata_updated_at": "2026-01-01T00:00:00",
        },
    )
    test_client.post(
        "/filmweb/watched",
        json={
            "id_media": 991122335,
            "filmweb_id": "user_fw_ttl_reset",
            "media_type": "film",
            "title": "Z Metadanymi",
            "rate": 8,
        },
    )

    reset = test_client.get("/tasks/reset/metadata-ttl")
    assert reset.status_code == 200
    assert reset.json() >= 1

    media = test_client.get("/filmweb/media/991122335").json()
    assert media["metadata_updated_at"] is None
    tasks = test_client.get("/tasks/summary").json()
    assert tasks["by_type"]["scrap_filmweb_movie"] >= 1



def test_full_watchlist_cycle_for_sucheta348_and_tirstus(test_client: TestClient):
    from filman_reports.summary_service import compute_summary, group_from_exports

    users = {
        "sucheta348": 881122001,
        "tirstus": 881122002,
    }
    for filmweb_id, discord_id in users.items():
        _create_user_with_mapping(test_client, discord_id, filmweb_id)
        test_client.post(
            "/filmweb/watched",
            json={
                "id_media": 930003,
                "filmweb_id": filmweb_id,
                "media_type": "film",
                "title": "Wspólny Obejrzany",
                "rate": 8,
            },
        )
        for media_type, entity in (("film", 930001), ("serial", 930002)):
            response = test_client.post(
                "/filmweb/watchlist/sync",
                json={
                    "filmweb_id": filmweb_id,
                    "media_type": media_type,
                    "media_ids": [entity],
                    "items": [{"id_media": entity, "priority": 3}],
                },
            )
            assert response.status_code == 200
            stored = test_client.get(
                f"/filmweb/watchlist/{filmweb_id}", params={"media_type": media_type}
            ).json()
            assert [item["id_media"] for item in stored] == [entity]

    exports = {
        filmweb_id: test_client.get(
            "/filmweb/user/watched/export", params={"filmweb_id": filmweb_id}
        ).json()
        for filmweb_id in users
    }
    summary = compute_summary(group_from_exports(exports), period="all")
    self_watchlist = summary["watchlist"]
    assert self_watchlist["shared_count"] == 2
    assert {item["id"] for item in self_watchlist["shared"]} == {930001, 930002}


def test_local_mapping_list_and_genre_autocomplete_endpoints(test_client: TestClient):
    ania_id = _create_user_with_mapping(test_client, 901, "ania")
    janek_id = _create_user_with_mapping(test_client, 902, "janek")

    mappings = test_client.get("/filmweb/user/mappings")
    assert mappings.status_code == 200
    payload = mappings.json()
    assert {(row["filmweb_id"], row["discord_id"]) for row in payload} == {
        ("ania", 901),
        ("janek", 902),
    }
    assert {row["user_id"] for row in payload} == {ania_id, janek_id}

    media_payload = {
        "id": 930101,
        "media_type": "film",
        "title": "Genre Test",
        "year": 2024,
        "tags": [
            {"type": "genre", "external_id": 11, "name": "Sci-Fi"},
            {"type": "genre", "external_id": 12, "name": "Komedia"},
        ],
    }
    assert test_client.post("/filmweb/media", json=media_payload).status_code == 200

    genres = test_client.get("/filmweb/genres")
    assert genres.status_code == 200
    assert genres.json() == ["Komedia", "Sci-Fi"]