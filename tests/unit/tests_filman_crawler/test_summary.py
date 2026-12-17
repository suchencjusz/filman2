"""Unit tests for N-user summary_service and summary_export."""

import io
import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from PIL import Image

from filman_reports.summary_export import _plural_pl, export_png, export_summary
from filman_reports.summary_service import (
    UserWatchEntry,
    WatchedItem,
    WatchedPair,
    build_poster_url,
    compute_summary,
    filter_pairs,
    group_from_exports,
    list_people,
    load_watched_group,
    load_watched_pairs,
    pairs_from_exports,
)


def _make_sample_pairs() -> list[WatchedPair]:
    return [
        WatchedPair(
            media_id=1,
            title="Diuna",
            media_type="movie",
            year=2021,
            watch_date=date(2026, 1, 10),
            rate_a=9,
            rate_b=9,
            genres=("Sci-Fi", "Dramat"),
            poster_url="https://example.com/1.jpg",
            duration_minutes=155,
        ),
        WatchedPair(
            media_id=2,
            title="Słaby Film",
            media_type="movie",
            year=2015,
            watch_date=date(2026, 1, 20),
            rate_a=2,
            rate_b=3,
            genres=("Komedia",),
            poster_url="https://example.com/2.jpg",
            duration_minutes=95,
        ),
        WatchedPair(
            media_id=3,
            title="Kontrowersyjny Serial",
            media_type="series",
            year=2023,
            watch_date=date(2026, 2, 15),
            rate_a=4,
            rate_b=9,
            genres=("Sci-Fi", "Thriller"),
            poster_url="https://example.com/3.jpg",
            duration_minutes=300,
        ),
        WatchedPair(
            media_id=4,
            title="Średniak",
            media_type="movie",
            year=1999,
            watch_date=date(2026, 2, 18),
            rate_a=6,
            rate_b=7,
            genres=("Dramat",),
            poster_url=None,
            duration_minutes=110,
        ),
        WatchedPair(
            media_id=5,
            title="Bez Daty",
            media_type="movie",
            year=2005,
            watch_date=None,
            rate_a=8,
            rate_b=8,
            genres=("Akcja",),
        ),
        WatchedPair(
            media_id=6,
            title="Stary Seans",
            media_type="movie",
            year=1985,
            watch_date=date(2024, 5, 1),
            rate_a=7,
            rate_b=7,
            genres=("Akcja",),
        ),
    ]


class TestSummaryService(unittest.TestCase):
    def test_filter_last_year_skips_null_and_old(self):
        pairs = _make_sample_pairs()
        filtered, start, end = filter_pairs(
            pairs, period="last_year", reference_date=date(2026, 3, 1)
        )
        titles = {p.title for p in filtered}
        self.assertEqual(titles, {"Diuna", "Słaby Film", "Kontrowersyjny Serial", "Średniak"})
        self.assertEqual(start, date(2025, 3, 1))
        self.assertEqual(end, date(2026, 3, 1))

    def test_filter_explicit_dates_and_all(self):
        pairs = _make_sample_pairs()
        filtered, _, _ = filter_pairs(
            pairs, period="all", date_from="2026-02-01", date_to="2026-02-28"
        )
        self.assertEqual({p.title for p in filtered}, {"Kontrowersyjny Serial", "Średniak"})

        all_pairs, start, end = filter_pairs(pairs, period="all")
        self.assertEqual(len(all_pairs), 6)
        self.assertIsNone(start)
        self.assertIsNone(end)

    def test_empty_result_safe_no_zero_division(self):
        summary = compute_summary(
            [], person_a="ania", person_b="janek", period="last_year", reference_date=date(2026, 3, 1)
        )
        self.assertEqual(summary["meta"]["participants"], ["ania", "janek"])
        self.assertEqual(summary["basics"]["total_count"], 0)
        self.assertIsNone(summary["basics"]["total_duration_minutes"])
        self.assertEqual(summary["ratings"]["agreement_pct"], 0.0)
        self.assertIsNone(summary["ratings"]["pearson_r"])
        self.assertEqual(summary["ratings"]["bias"]["harsher_by"], 0.0)
        self.assertEqual(summary["titles"], [])

    def test_pearson_bias_quadrants_and_dynamics(self):
        pairs = _make_sample_pairs()
        summary = compute_summary(
            pairs,
            person_a="ania",
            person_b="janek",
            period="last_year",
            reference_date=date(2026, 3, 1),
        )
        basics = summary["basics"]
        self.assertEqual(basics["total_count"], 4)
        self.assertEqual(basics["movies_count"], 3)
        self.assertEqual(basics["series_count"], 1)
        # Only movies contribute to screen time; the series is counted separately.
        self.assertEqual(basics["total_duration_minutes"], 360)
        self.assertEqual(basics["series_duration_minutes"], 300)
        self.assertEqual(basics["first_watch_date"], "2026-01-10")
        self.assertEqual(basics["last_watch_date"], "2026-02-18")

        ratings = summary["ratings"]
        # ania: [9, 2, 4, 6] mean=5.25; janek: [9, 3, 9, 7] mean=7.0
        self.assertAlmostEqual(ratings["by_user"]["ania"]["mean"], 5.25)
        self.assertAlmostEqual(ratings["by_user"]["janek"]["mean"], 7.0)
        self.assertEqual(ratings["bias"]["harsher_person"], "ania")
        self.assertAlmostEqual(ratings["bias"]["harsher_by"], 1.75)
        self.assertEqual(ratings["bias"]["wider_spread_person"], "ania")
        self.assertIsNotNone(ratings["pearson_r"])
        self.assertGreater(ratings["pearson_r"], 0.5)

        self.assertEqual(
            ratings["quadrants"],
            {"shared_hits": 1, "shared_flops": 1, "controversies": 1, "middle": 1},
        )
        self.assertEqual(summary["extremes"]["top_3"][0]["title"], "Diuna")
        self.assertEqual(summary["extremes"]["bottom_3"][0]["title"], "Słaby Film")
        self.assertEqual(
            summary["extremes"]["biggest_disagreements_3"][0]["title"], "Kontrowersyjny Serial"
        )


    def test_pearson_zero_variance_returns_none(self):
        pairs = [
            WatchedPair(1, "A", "movie", 2020, date(2026, 1, 1), 7, 8),
            WatchedPair(2, "B", "movie", 2021, date(2026, 1, 2), 7, 9),
        ]
        summary = compute_summary(pairs, period="all")
        self.assertIsNone(summary["ratings"]["pearson_r"])

    def test_sqlite_loader_without_optional_columns(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE users (id INTEGER PRIMARY KEY, discord_id INTEGER);
                CREATE TABLE filmweb_user_mapping (id INTEGER PRIMARY KEY, user_id INTEGER, filmweb_id TEXT);
                CREATE TABLE filmweb_movies (id INTEGER PRIMARY KEY, title TEXT, year INTEGER, poster_url TEXT, community_rate REAL, critics_rate REAL);
                CREATE TABLE filmweb_series (id INTEGER PRIMARY KEY, title TEXT, year INTEGER, poster_url TEXT, community_rate REAL, critics_rate REAL, other_year INTEGER);
                CREATE TABLE filmweb_user_watched_movies (id_media INTEGER, filmweb_id TEXT, date TEXT, rate INTEGER, comment TEXT, favorite INTEGER);
                CREATE TABLE filmweb_user_watched_series (id_media INTEGER, filmweb_id TEXT, date TEXT, rate INTEGER, comment TEXT, favorite INTEGER);

                INSERT INTO filmweb_user_mapping VALUES (1, 1, 'ania'), (2, 2, 'janek');
                INSERT INTO filmweb_movies VALUES (10, 'Incepcja', 2010, NULL, 8.2, 7.5);
                INSERT INTO filmweb_user_watched_movies VALUES
                    (10, 'ania', '2026-01-05 20:00:00', 9, NULL, 1),
                    (10, 'janek', '2026-01-05 20:00:00', 8, NULL, 0);
                """
            )
            conn.close()

            db_url = f"sqlite:///{db_path}"
            people = list_people(db_url=db_url)
            self.assertEqual([p["filmweb_id"] for p in people], ["ania", "janek"])
            pairs = load_watched_pairs("ania", "janek", db_url=db_url)
            self.assertEqual(len(pairs), 1)
            self.assertEqual(pairs[0].title, "Incepcja")
            self.assertEqual(pairs[0].by_user["ania"].rate, 9)
            self.assertTrue(pairs[0].by_user["ania"].favorite)

    def test_build_poster_url(self):
        self.assertEqual(
            build_poster_url("/00/21/21/8021517_1.$.jpg"),
            "https://fwcdn.pl/fpo/00/21/21/8021517_1.8.webp",
        )
        self.assertEqual(
            build_poster_url("00/21/21/8021517_1.$.png"),
            "https://fwcdn.pl/fpo/00/21/21/8021517_1.8.webp",
        )
        self.assertEqual(
            build_poster_url("https://example.com/1.jpg"),
            "https://example.com/1.jpg",
        )
        self.assertIsNone(build_poster_url(None))
        self.assertIsNone(build_poster_url("   "))

    def test_zero_rate_treated_as_none(self):
        pairs = [
            WatchedPair(1, "Film A", "movie", 2020, date(2026, 1, 1), 0, 8),
            WatchedPair(2, "Film B", "movie", 2021, date(2026, 1, 2), 9, 9),
        ]
        summary = compute_summary(pairs, person_a="ania", person_b="janek", period="all")
        self.assertEqual(summary["ratings"]["rated_count"], 1)
        self.assertAlmostEqual(summary["ratings"]["by_user"]["ania"]["mean"], 9.0)
        self.assertAlmostEqual(summary["ratings"]["by_user"]["janek"]["mean"], 9.0)
        by_id = {t["id"]: t for t in summary["titles"]}
        self.assertIsNone(by_id[1]["by_user"]["ania"]["rate"])
        self.assertIsNone(by_id[1]["avg_rate"])
        self.assertIsNone(by_id[1]["spread"])

    def test_crowd_critics_gems_favorites_and_recommendations_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE users (id INTEGER PRIMARY KEY, discord_id INTEGER);
                CREATE TABLE filmweb_user_mapping (id INTEGER PRIMARY KEY, user_id INTEGER, filmweb_id TEXT);
                CREATE TABLE filmweb_movies (id INTEGER PRIMARY KEY, title TEXT, year INTEGER, poster_url TEXT, community_rate REAL, critics_rate REAL);
                CREATE TABLE filmweb_series (id INTEGER PRIMARY KEY, other_year INTEGER, title TEXT, year INTEGER, poster_url TEXT, community_rate REAL, critics_rate REAL);
                CREATE TABLE filmweb_user_watched_movies (id_media INTEGER, filmweb_id TEXT, date TEXT, rate INTEGER, comment TEXT, favorite INTEGER);
                CREATE TABLE filmweb_user_watched_series (id_media INTEGER, filmweb_id TEXT, date TEXT, rate INTEGER, comment TEXT, favorite INTEGER);

                INSERT INTO filmweb_user_mapping VALUES (1, 1, 'ania'), (2, 2, 'janek');

                -- Shared movies
                INSERT INTO filmweb_movies VALUES
                    (10, 'Ukryta Perła', 2019, '/00/21/21/8021517_1.$.jpg', 5.8, 6.2),
                    (11, 'Przehajp', 2022, NULL, 8.2, 8.5);
                -- Solo movie by ania (high rate -> recommended for janek)
                INSERT INTO filmweb_movies VALUES
                    (12, 'Solo Ani Hit', 2020, '/11/22/33/999_1.$.jpg', 7.9, 8.0),
                    (13, 'Solo Ani Słabe', 2021, NULL, 5.0, 5.0);

                -- Shared series & Solo series by janek (favorite -> recommended for ania)
                INSERT INTO filmweb_series VALUES
                    (20, 2023, 'Wspólny Serial', 2021, NULL, 7.5, 7.8),
                    (21, NULL, 'Solo Janka Serial', 2024, '/44/55/66/777_1.$.jpg', 8.1, 8.4);

                INSERT INTO filmweb_user_watched_movies VALUES
                    (10, 'ania', '2026-01-05 20:00:00', 9, 'Świetne!', 1),
                    (10, 'janek', '2026-01-05 20:00:00', 8, 'Zgoda', 1),
                    (11, 'ania', '2026-01-10 20:00:00', 4, NULL, 0),
                    (11, 'janek', '2026-01-10 20:00:00', 5, NULL, 0),
                    (12, 'ania', '2026-01-12 20:00:00', 9, 'Polecam', 0),
                    (13, 'ania', '2026-01-13 20:00:00', 4, NULL, 0);

                INSERT INTO filmweb_user_watched_series VALUES
                    (20, 'ania', '2026-02-01 20:00:00', 8, NULL, 0),
                    (20, 'janek', '2026-02-01 20:00:00', 7, NULL, 1),
                    (21, 'janek', '2026-02-05 20:00:00', 0, 'Arcydzieło', 1);
                """
            )
            conn.close()

            db_url = f"sqlite:///{db_path}"
            pairs = load_watched_pairs("ania", "janek", db_url=db_url)
            summary = compute_summary(pairs, person_a="ania", person_b="janek", period="all")

            # Posters normalized & by_user structure
            by_id = {t["id"]: t for t in summary["titles"]}
            self.assertEqual(
                by_id[10]["poster_url"],
                "https://fwcdn.pl/fpo/00/21/21/8021517_1.8.webp",
            )
            self.assertEqual(by_id[10]["by_user"]["ania"]["comment"], "Świetne!")
            self.assertEqual(by_id[10]["by_user"]["janek"]["comment"], "Zgoda")
            self.assertEqual(by_id[10]["max_days_diff"], 0)
            self.assertEqual(by_id[10]["spread"], 1)

            # Favorites
            self.assertEqual(summary["favorites"]["by_user_count"]["ania"], 1)
            self.assertEqual(summary["favorites"]["by_user_count"]["janek"], 2)
            self.assertEqual(summary["favorites"]["shared_count"], 1)
            self.assertEqual(summary["favorites"]["shared"][0]["title"], "Ukryta Perła")
            self.assertEqual(summary["favorites"]["any_count"], 2)

            # Crowd & Critics
            mv = summary["crowd_and_critics"]["movies"]
            self.assertAlmostEqual(mv["by_user"]["ania"]["mean"], 6.5)
            self.assertAlmostEqual(mv["by_user"]["janek"]["mean"], 6.5)
            self.assertAlmostEqual(mv["mean_community"], 7.0)
            self.assertAlmostEqual(mv["mean_critics"], 7.35)
            self.assertAlmostEqual(mv["by_user"]["ania"]["vs_community"], -0.5)

            # Hidden gems & Overhyped
            self.assertEqual([g["title"] for g in summary["extremes"]["hidden_gems"]], ["Ukryta Perła"])
            self.assertEqual([o["title"] for o in summary["extremes"]["overhyped"]], ["Przehajp"])

            # Profiles & Recommendations
            self.assertEqual(summary["profiles"]["ania"]["total_count"], 5)
            self.assertEqual(summary["profiles"]["janek"]["total_count"], 4)
            self.assertAlmostEqual(summary["profiles"]["ania"]["coverage_pct"], 60.0)
            self.assertAlmostEqual(summary["profiles"]["janek"]["coverage_pct"], 75.0)

            recs_for_a = summary["recommendations"]["ania"]
            self.assertEqual([r["title"] for r in recs_for_a], ["Solo Janka Serial"])
            self.assertEqual(
                recs_for_a[0]["poster_url"],
                "https://fwcdn.pl/fpo/44/55/66/777_1.8.webp",
            )
            recs_for_b = summary["recommendations"]["janek"]
            self.assertEqual([r["title"] for r in recs_for_b], ["Solo Ani Hit"])
            self.assertEqual(recs_for_b[0]["group_avg"], 9.0)
            self.assertEqual(recs_for_b[0]["recommend_count"], 1)
            self.assertIn("ratings", recs_for_b[0])

    def test_three_users_group_and_max_days_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test3.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE filmweb_user_mapping (id INTEGER PRIMARY KEY, user_id INTEGER, filmweb_id TEXT);
                CREATE TABLE filmweb_movies (id INTEGER PRIMARY KEY, title TEXT, year INTEGER, poster_url TEXT, community_rate REAL, critics_rate REAL);
                CREATE TABLE filmweb_series (id INTEGER PRIMARY KEY, other_year INTEGER, title TEXT, year INTEGER, poster_url TEXT, community_rate REAL, critics_rate REAL);
                CREATE TABLE filmweb_user_watched_movies (id_media INTEGER, filmweb_id TEXT, date TEXT, rate INTEGER, comment TEXT, favorite INTEGER);
                CREATE TABLE filmweb_user_watched_series (id_media INTEGER, filmweb_id TEXT, date TEXT, rate INTEGER, comment TEXT, favorite INTEGER);

                INSERT INTO filmweb_user_mapping VALUES (1, 1, 'ania'), (2, 2, 'janek'), (3, 3, 'piotr');

                -- Movie 1: watched by all 3 on same day (2025 -> 0-1 lat)
                -- Movie 2: watched by all 3 with 10 days diff (> 30 days after Movie 1 -> Chapter 2; 2000 -> 16+ lat)
                -- Movie 3: watched only by ania & janek (NOT piotr -> excluded from shared, recommended for piotr)
                INSERT INTO filmweb_movies VALUES
                    (1, 'Świeżynka', 2025, NULL, 7.2, 7.0),
                    (2, 'Klasyk', 2000, NULL, 8.0, 8.1),
                    (3, 'Dla Piotra', 2022, NULL, 7.8, 7.5);

                INSERT INTO filmweb_user_watched_movies VALUES
                    (1, 'ania',  '2026-01-01', 9, 'Super', 1),
                    (1, 'janek', '2026-01-01', 8, NULL,    1),
                    (1, 'piotr', '2026-01-01', 7, 'Ok',    1),
                    (2, 'ania',  '2026-03-01', 6, NULL,    0),
                    (2, 'janek', '2026-03-05', 8, NULL,    1),
                    (2, 'piotr', '2026-03-11', 9, NULL,    0),
                    (3, 'ania',  '2026-02-01', 9, NULL,    1),
                    (3, 'janek', '2026-02-01', 8, NULL,    0);
                """
            )
            conn.close()

            db_url = f"sqlite:///{db_path}"
            items = load_watched_group(["ania", "janek", "piotr"], db_url=db_url)
            self.assertEqual(len(items), 2)
            summary = compute_summary(items, period="all")

            self.assertEqual(summary["meta"]["participants"], ["ania", "janek", "piotr"])
            self.assertEqual(summary["basics"]["total_count"], 2)
            self.assertEqual(len(summary["ratings"]["pairwise"]), 3)
            self.assertIsNotNone(summary["ratings"]["pearson_r"])

            by_id = {t["id"]: t for t in summary["titles"]}
            self.assertEqual(by_id[1]["max_days_diff"], 0)
            self.assertEqual(by_id[1]["spread"], 2)
            self.assertEqual(by_id[2]["max_days_diff"], 10)
            self.assertEqual(by_id[2]["spread"], 3)

            # Favorites: Movie 1 is shared by all 3; Movie 2 has janek's heart (any_count=2)
            self.assertEqual(summary["favorites"]["shared_count"], 1)
            self.assertEqual(summary["favorites"]["any_count"], 2)

            # Recommendations for piotr should include "Dla Piotra"
            self.assertEqual([r["title"] for r in summary["recommendations"]["piotr"]], ["Dla Piotra"])
            self.assertEqual(summary["recommendations"]["piotr"][0]["group_avg"], 8.5)
            self.assertEqual(summary["recommendations"]["piotr"][0]["recommend_count"], 2)

    def test_pairs_from_exports_and_group_from_exports(self):
        exp_a = {
            "movies": [{"id": 1, "title": "Diuna", "year": 2021, "user_rate": 9, "date_watched": "2026-01-10"}],
            "series": [{"id": 2, "title": "Dark", "year": 2017, "user_rate": 10, "date_watched": "2026-02-01"}],
        }
        exp_b = {
            "movies": [{"id": 1, "title": "Diuna", "year": 2021, "user_rate": 8, "date_watched": "2026-01-10"}],
            "series": [{"id": 99, "title": "Inny", "year": 2020, "user_rate": 5, "date_watched": "2026-02-01"}],
        }
        pairs = pairs_from_exports(exp_a, exp_b)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0].title, "Diuna")
        self.assertEqual(pairs[0].by_user["Osoba A"].rate, 9)
        self.assertEqual(pairs[0].by_user["Osoba B"].rate, 8)

        group = group_from_exports({"ania": exp_a, "janek": exp_b})
        summary = compute_summary(group, period="all")
        self.assertEqual(summary["meta"]["participants"], ["ania", "janek"])
        self.assertEqual(summary["basics"]["total_count"], 1)



    def test_full_metadata_people_cinema_and_watchlist(self):
        shared_movie = {
            "id": 1,
            "title": "Wspólny Film",
            "original_title": "Shared Movie",
            "year": 2024,
            "duration": 120,
            "poster_url": "/00/01/02/3_1.$.jpg",
            "community_rate": 6.0,
            "community_votes": 12345,
            "critics_rate": 5.5,
            "user_rate": 9,
            "user_comment": "Świetne",
            "favorite": True,
            "seen_in_cinema": True,
            "date_watched": "2026-01-10",
            "tags": [
                {"type": "actor", "external_id": 101, "name": "Aktor A"},
                {"type": "director", "external_id": 202, "name": "Reżyser X"},
                {"type": "genre", "name": "Dramat"},
                {"type": "country", "name": "Polska"},
                {"type": "award", "name": "Oscar"},
            ],
        }
        shared_series = {
            "id": 2,
            "title": "Wspólny Serial",
            "year": 2023,
            "duration": 600,
            "episodes_count": 10,
            "seasons_count": 1,
            "community_rate": 7.5,
            "critics_rate": 7.0,
            "user_rate": 8,
            "favorite": False,
            "seen_in_cinema": False,
            "date_watched": "2026-02-01",
            "tags": [
                {"type": "actor", "name": "Aktor A"},
                {"type": "genre", "name": "Thriller"},
                {"type": "award", "name": "Festiwal"},
            ],
        }
        solo_movie = {
            "id": 4,
            "title": "Solo Ani",
            "year": 2020,
            "duration": 90,
            "user_rate": 8,
            "date_watched": "2026-03-01",
            "tags": [{"type": "actor", "name": "Aktor B"}, {"type": "genre", "name": "Komedia"}],
        }
        other_solo = {
            "id": 5,
            "title": "Solo Janka",
            "year": 2019,
            "duration": 100,
            "user_rate": 7,
            "date_watched": "2026-03-02",
            "tags": [{"type": "director", "name": "Reżyser Y"}, {"type": "country", "name": "USA"}],
        }
        exp_a = {
            "movies": [dict(shared_movie), solo_movie],
            "series": [dict(shared_series)],
            "watchlist": [
                {"id": 3, "media_type": "film", "title": "Wspólna Watchlista", "year": 2025, "priority": 3},
                {"id": 6, "media_type": "film", "title": "Tylko Ania", "year": 2025, "priority": 1},
            ],
        }
        exp_b = {
            "movies": [dict(shared_movie, user_rate=7, seen_in_cinema=True), other_solo],
            "series": [dict(shared_series, user_rate=9)],
            "watchlist": [
                {"id": 3, "media_type": "film", "title": "Wspólna Watchlista", "year": 2025, "priority": 5}
            ],
        }

        summary = compute_summary(
            group_from_exports({"ania": exp_a, "janek": exp_b}),
            period="all",
        )

        self.assertEqual(summary["meta"]["participants"], ["ania", "janek"])
        self.assertEqual(summary["basics"]["total_count"], 2)
        self.assertEqual(summary["basics"]["movies_count"], 1)
        self.assertEqual(summary["basics"]["series_count"], 1)
        self.assertEqual(summary["basics"]["total_duration_minutes"], 120)
        self.assertEqual(summary["basics"]["series_duration_minutes"], 600)


        actors_most = [entry["name"] for entry in summary["people"]["group"]["actors"]["most_watched"]]
        directors_most = [entry["name"] for entry in summary["people"]["group"]["directors"]["most_watched"]]
        self.assertIn("Aktor A", actors_most)
        self.assertIn("Reżyser X", directors_most)
        self.assertIn("Aktor A", [entry["name"] for entry in summary["people"]["by_user"]["ania"]["actors"]["most_watched"]])
        actor_entry = next(entry for entry in summary["people"]["group"]["actors"]["most_watched"] if entry["name"] == "Aktor A")
        director_entry = next(entry for entry in summary["people"]["group"]["directors"]["most_watched"] if entry["name"] == "Reżyser X")
        self.assertEqual(actor_entry["id"], 101)
        self.assertEqual(director_entry["id"], 202)

        self.assertIn("Dramat", [entry["name"] for entry in summary["genres"]["most_watched"]])
        self.assertIn("Polska", [entry["name"] for entry in summary["countries"]["most_watched"]])
        self.assertEqual(summary["awards"]["count"], 2)
        self.assertIn("Oscar", [entry["name"] for entry in summary["awards"]["most_watched"]])

        self.assertEqual(summary["cinema"]["shared_outing_count"], 1)
        self.assertEqual(summary["cinema"]["by_user"]["ania"], 1)
        self.assertEqual(summary["cinema"]["by_user"]["janek"], 1)
        self.assertEqual(summary["cinema"]["shared_outings"][0]["title"], "Wspólny Film")

        self.assertEqual(summary["watchlist"]["shared_count"], 1)
        self.assertEqual(summary["watchlist"]["shared"][0]["title"], "Wspólna Watchlista")
        self.assertEqual(summary["watchlist"]["shared"][0]["by_user"]["ania"]["priority"], 3)
        self.assertEqual(summary["watchlist"]["shared"][0]["by_user"]["janek"]["priority"], 5)
        self.assertEqual(summary["watchlist"]["by_user"], {"ania": 2, "janek": 1})

        dataset = summary["dataset"]
        self.assertEqual(dataset["users"], ["ania", "janek"])
        dataset_ids = {item["id"] for item in dataset["items"]}
        self.assertEqual(dataset_ids, {1, 2, 4, 5})
        shared = next(item for item in dataset["items"] if item["id"] == 1)
        self.assertEqual(shared["tags"]["actors"], ["Aktor A"])
        self.assertEqual(shared["community_votes"], 12345)
        self.assertTrue(shared["by_user"]["ania"]["seen_in_cinema"])
        self.assertEqual(shared["by_user"]["ania"]["comment"], "Świetne")
        self.assertEqual({item["id"] for item in dataset["watchlist"]}, {3, 6})
        shared_watchlist = next(item for item in dataset["watchlist"] if item["id"] == 3)
        self.assertEqual(shared_watchlist["by_user"]["ania"]["priority"], 3)
        self.assertEqual(shared_watchlist["by_user"]["janek"]["priority"], 5)


    def test_missing_fields_and_none_values_are_safe(self):
        exp_a = {
            "movies": [{"id": 1, "title": "Bez Metadanych", "user_rate": None, "date_watched": None}],
            "series": [{"id": 2, "title": "Serial Bez Danych", "duration": None}],
        }
        exp_b = {
            "movies": [{"id": 1, "title": "Bez Metadanych", "user_rate": None, "date_watched": None}],
            "series": [{"id": 2, "title": "Serial Bez Danych", "duration": None}],
        }
        summary = compute_summary(group_from_exports({"a": exp_a, "b": exp_b}), period="all")
        self.assertEqual(summary["basics"]["total_count"], 2)
        self.assertIsNone(summary["basics"]["total_duration_minutes"])
        self.assertEqual(summary["people"]["group"]["actors"]["most_watched"], [])
        self.assertEqual(summary["genres"]["most_watched"], [])
        self.assertEqual(summary["cinema"]["shared_outing_count"], 0)
        self.assertEqual(summary["watchlist"]["shared_count"], 0)
        first = summary["dataset"]["items"][0]
        self.assertEqual(first["tags"]["actors"], [])
        self.assertIsNone(first["community_rate"])


    def test_sqlalchemy_loader_reads_unified_schema_with_tags(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from filman_server.database import models

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "unified.db"
            engine = create_engine(f"sqlite:///{db_path}")
            models.Base.metadata.create_all(engine)
            Session = sessionmaker(bind=engine)
            session = Session()
            try:
                users = [models.User(discord_id=1), models.User(discord_id=2)]
                session.add_all(users)
                session.flush()
                session.add_all(
                    [
                        models.FilmWebUserMapping(user_id=users[0].id, filmweb_id="ania"),
                        models.FilmWebUserMapping(user_id=users[1].id, filmweb_id="janek"),
                    ]
                )
                media = models.FilmWebMedia(
                    id=10,
                    media_type="film",
                    title="Metadane",
                    original_title="Metadata",
                    year=2022,
                    duration=101,
                    poster_url="/00/01/02/3_1.$.jpg",
                    community_rate=7.5,
                    critics_rate=8.0,
                )
                media.tags = [
                    models.FilmWebTag(type="actor", external_id=1, name="Aktor"),
                    models.FilmWebTag(type="director", external_id=2, name="Reżyser"),
                    models.FilmWebTag(type="genre", external_id=3, name="Dramat"),
                    models.FilmWebTag(type="country", external_id=4, name="Polska"),
                    models.FilmWebTag(type="award", external_id=5, name="Oscar"),
                ]
                session.add(media)
                session.flush()
                for index, filmweb_id in enumerate(("ania", "janek")):
                    session.add(
                        models.FilmWebUserWatched(
                            id_media=10,
                            filmweb_id=filmweb_id,
                            date=date(2026, 1, 10),
                            rate=9 - index,
                            favorite=True,
                            seen_in_cinema=True,
                        )
                    )
                session.add_all(
                    [
                        models.FilmWebUserWatchlist(id_media=10, filmweb_id="ania", priority=1),
                        models.FilmWebUserWatchlist(id_media=10, filmweb_id="janek", priority=1),
                    ]
                )
                session.commit()
            finally:
                session.close()
                engine.dispose()

            db_url = f"sqlite:///{db_path}"
            result = load_watched_group(["ania", "janek"], db_url=db_url)
            self.assertEqual(len(result), 1)
            item = result[0]
            self.assertEqual(item.original_title, "Metadata")
            self.assertEqual(item.duration_minutes, 101)
            self.assertEqual(item.tags["actors"], ["Aktor"])
            self.assertEqual(item.tags["directors"], ["Reżyser"])
            self.assertEqual(item.tags["awards"], ["Oscar"])
            self.assertTrue(item.by_user["ania"].seen_in_cinema)
            self.assertEqual(result.context["watchlist_by_user"]["ania"][0]["title"], "Metadane")


    def test_cinema_outings_group_same_day_pairs_with_three_users(self):
        movie = {
            "id": 77,
            "title": "Wspólny Seans",
            "year": 2025,
            "duration": 100,
            "seen_in_cinema": True,
            "date_watched": "2026-01-10",
            "user_rate": 8,
        }
        exp_a = {"movies": [dict(movie, date_watched="2026-01-10")]}
        exp_b = {"movies": [dict(movie, date_watched="2026-01-10")]}
        exp_c = {"movies": [dict(movie, date_watched="2026-01-15")]}

        summary = compute_summary(
            group_from_exports({"ania": exp_a, "janek": exp_b, "piotr": exp_c}),
            period="all",
        )

        self.assertEqual(summary["cinema"]["titles_with_cinema"], 1)
        self.assertEqual(summary["cinema"]["shared_outing_count"], 1)
        outing = summary["cinema"]["shared_outings"][0]
        self.assertEqual(outing["date"], "2026-01-10")
        self.assertEqual(outing["users"], ["ania", "janek"])

    def test_best_rated_people_require_two_rated_titles(self):
        exp_a = {
            "movies": [
                {
                    "id": 1,
                    "title": "Oceniony",
                    "user_rate": 9,
                    "tags": [{"type": "actor", "name": "Aktor Test"}],
                },
                {
                    "id": 2,
                    "title": "Nieoceniony",
                    "user_rate": 8,
                    "tags": [{"type": "actor", "name": "Aktor Test"}],
                },
            ]
        }
        exp_b = {
            "movies": [
                {"id": 1, "title": "Oceniony", "user_rate": 9},
                {"id": 2, "title": "Nieoceniony", "user_rate": None},
            ]
        }

        summary = compute_summary(
            group_from_exports({"ania": exp_a, "janek": exp_b}),
            period="all",
        )

        actors = summary["people"]["group"]["actors"]
        most_names = [entry["name"] for entry in actors["most_watched"]]
        best_names = [entry["name"] for entry in actors["best_rated"]]
        self.assertIn("Aktor Test", most_names)
        self.assertNotIn("Aktor Test", best_names)
        most_entry = next(entry for entry in actors["most_watched"] if entry["name"] == "Aktor Test")
        self.assertEqual(most_entry["count"], 2)
        self.assertEqual(most_entry["rated_count"], 1)

class TestSummaryExport(unittest.TestCase):
    def test_export_html_and_png_with_mocked_posters_and_3_users(self):
        items = [
            WatchedItem(
                media_id=1,
                title="Diuna",
                media_type="movie",
                year=2021,
                watch_date=date(2026, 1, 10),
                poster_url="https://example.com/1.jpg",
                community_rate=8.2,
                critics_rate=7.9,
                by_user={
                    "ania": UserWatchEntry(rate=9, watch_date=date(2026, 1, 10), comment="Świetne", favorite=True),
                    "janek": UserWatchEntry(rate=8, watch_date=date(2026, 1, 10), comment=None, favorite=True),
                    "piotr": UserWatchEntry(rate=6, watch_date=date(2026, 1, 15), comment="Ok", favorite=False),
                },
            )
        ]
        summary = compute_summary(
            items,
            participants=["ania", "janek", "piotr"],
            period="last_year",
            reference_date=date(2026, 3, 1),
        )

        buf = io.BytesIO()
        Image.new("RGB", (100, 150), (40, 80, 120)).save(buf, format="PNG")
        poster_bytes = buf.getvalue()

        def fake_fetcher(url: str) -> bytes | None:
            return poster_bytes if url.endswith("1.jpg") else None

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "output"
            html_path, png_path = export_summary(summary, out_dir=out_dir, poster_fetcher=fake_fetcher)

            self.assertTrue(html_path.exists())
            html_content = html_path.read_text(encoding="utf-8")
            self.assertIn("https://cdn.jsdelivr.net/npm/chart.js", html_content)
            self.assertIn("date-diff-group", html_content)
            self.assertIn("grouped: false", html_content)
            self.assertIn("crowdRowBars", html_content)
            self.assertIn("crowdRight", html_content)
            self.assertIn("flex-wrap: nowrap", html_content)
            self.assertIn("Warte nadrobienia", html_content)
            self.assertIn("team-bar", html_content)
            self.assertIn("user-pills", html_content)
            self.assertIn("data-pair", html_content)
            self.assertIn("genre-board", html_content)
            self.assertNotIn("genres-chart", html_content)
            self.assertIn("country-chart", html_content)
            self.assertIn("watchlist-list", html_content)
            self.assertIn("cinema-outings-list", html_content)
            self.assertIn("title-link", html_content)
            self.assertIn("person-link", html_content)
            self.assertIn("opinion-card", html_content)
            self.assertIn("Tyle spędziliście razem na samych filmach pełnometrażowych", html_content)
            self.assertIn("Ludzie ekipy", html_content)
            self.assertIn("people-table", html_content)
            self.assertIn("data-people-sort", html_content)
            self.assertIn("people-search", html_content)
            self.assertIn("Ulubiony", html_content)
            self.assertIn("Najczęstszy", html_content)
            self.assertIn("Najbardziej dzieli", html_content)
            self.assertIn("dossier-target", html_content)
            self.assertNotIn("people-wave", html_content)
            self.assertNotIn("roster-card", html_content)
            self.assertNotIn("people-grid", html_content)
            self.assertIn("novelty-card", html_content)
            self.assertIn("Jak szybko łapiecie nowości", html_content)
            self.assertIn("niche-card", html_content)
            self.assertIn("Mainstream czy nisza", html_content)
            self.assertNotIn("freshness", html_content)
            self.assertIn("Wasza historia", html_content)
            self.assertIn("history-heatmap", html_content)
            self.assertIn("history-highlights", html_content)
            self.assertIn("data-history-mode", html_content)
            self.assertIn("data-history-period=\"month\"", html_content)
            self.assertIn("TOGETHER_DAYS", html_content)
            self.assertIn("period-row", html_content)
            self.assertIn("formatPlRange", html_content)
            self.assertNotIn("Rozdziały historii", html_content)
            self.assertNotIn("chapter-gap-group", html_content)
            self.assertNotIn("monthly-chart", html_content)
            self.assertIn("mad_vs_community", html_content)
            self.assertIn("data-genre-sort", html_content)
            self.assertIn("data-genre-toggle", html_content)
            self.assertNotIn("genreByUser", html_content)
            self.assertIn("watchlist-sort", html_content)
            self.assertIn("watchlist-year-from", html_content)
            self.assertIn("chart-box-wide", html_content)
            self.assertIn("revolver-hub", html_content)
            self.assertIn("revolver-rotor", html_content)
            self.assertIn("stage-preview", html_content)
            self.assertIn("floating-team", html_content)
            self.assertIn("data-collapse=\"opinions\"", html_content)
            self.assertIn("data-collapse=\"watchlist\"", html_content)
            self.assertIn("data-collapse=\"titles\"", html_content)
            self.assertIn("pair-matrix", html_content)
            self.assertIn("novelty-grid", html_content)
            self.assertIn("data-niche-threshold", html_content)
            self.assertNotIn("Nowości vs Klasyka", html_content)
            self.assertIn("crowd-distance-pills", html_content)
            self.assertIn("crowd-mode-group", html_content)
            self.assertIn("data-crowd-mode", html_content)
            self.assertNotIn("crowd-underrated-list", html_content)
            self.assertIn("data-release-view", html_content)
            self.assertNotIn("release-users-toggle", html_content)
            self.assertIn("rec-counter", html_content)
            self.assertIn("floating-team-avatars", html_content)
            self.assertIn("data-release-clear", html_content)
            self.assertIn("data-rec-nav", html_content)
            self.assertNotIn("recMarquee", html_content)
            self.assertIn("pop-chart", html_content)
            self.assertIn("recommendations-stack", html_content)
            self.assertNotIn("years-chart", html_content)
            self.assertIn("Roczniki premier", html_content)
            self.assertIn("release-chart", html_content)
            self.assertIn("year-bin-group", html_content)
            self.assertNotIn("Dekady premiery", html_content)
            self.assertNotIn("decade-chart", html_content)
            self.assertIn("community_votes", html_content)
            self.assertIn("indexAxis: \"y\"", html_content)
            self.assertIn("pointHitRadius: 16", html_content)
            self.assertIn('interaction: { mode: "index", intersect: false }', html_content)
            self.assertIn("countryLabel", html_content)
            self.assertNotIn("kpi-grid", html_content)
            self.assertIn("Średnia ocena", html_content)
            self.assertIn("titles-table", html_content)
            self.assertIn("summaryWatchlistShared", html_content)
            self.assertIn("Funkcja tymczasowo niedostępna", html_content)
            self.assertIn('<script id="report-data" type="application/json">', html_content)
            self.assertIn("Diuna", html_content)

            start_idx = html_content.index('<script id="report-data" type="application/json">') + len(
                '<script id="report-data" type="application/json">'
            )
            end_idx = html_content.index("</script>", start_idx)
            parsed = json.loads(html_content[start_idx:end_idx])
            self.assertEqual(parsed["meta"]["participants"], ["ania", "janek", "piotr"])
            self.assertEqual(parsed["basics"]["total_count"], 1)
            self.assertEqual(parsed["dataset"]["users"], ["ania", "janek", "piotr"])
            self.assertEqual(len(parsed["dataset"]["items"]), 1)
            self.assertEqual(len(parsed["dataset"]["items"][0]["by_user"]), 3)

            self.assertTrue(png_path.exists())
            with Image.open(png_path) as im:
                self.assertEqual(im.size, (900, 1200))
                self.assertEqual(im.format, "PNG")

    def test_export_png_tolerates_missing_and_null_data(self):
        broken = {
            "meta": {"participants": ["a", "b", "c", "d", "e"]},
            "basics": {"total_count": None, "movies_count": None, "total_duration_minutes": "n/a"},
            "ratings": {"agreement_pct": None, "rated_count": None},
            "cinema": {"pct": None, "shared_outing_count": None},
            "genres": {"most_watched": [{"name": None}]},
            "people": None,
            "extremes": {"top_3": [{"id": None, "title": None, "by_user": None}]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            for index, payload in enumerate(({}, broken)):
                path = export_png(payload, Path(tmp) / f"card{index}.png")
                with Image.open(path) as im:
                    self.assertEqual(im.size, (900, 1200))

    def test_export_png_crops_posters_instead_of_stretching(self):
        buf = io.BytesIO()
        landscape = Image.new("RGB", (400, 200), (255, 255, 255))
        landscape.paste((255, 0, 0), (0, 0, 100, 200))  # left quarter red, would be squeezed if stretched
        landscape.save(buf, format="PNG")
        summary = {
            "meta": {"participants": ["ania", "janek"], "generated_at": "2026-01-01T00:00:00"},
            "extremes": {"top_3": [{"id": 1, "title": "Film", "poster_url": "/a/1.jpg", "avg_rate": 8.0, "by_user": {}}]},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = export_png(summary, Path(tmp) / "card.png", poster_fetcher=lambda url: buf.getvalue())
            with Image.open(path) as im:
                # A centre crop of a 2:1 image into a portrait slot drops the red edge entirely.
                self.assertEqual(im.getpixel((100, 700))[:3], (255, 255, 255))

    def test_plural_pl_forms(self):
        forms = ("film", "filmy", "filmów")
        self.assertEqual([_plural_pl(n, *forms) for n in (1, 2, 5, 12, 22, 112, 0)],
                         ["film", "filmy", "filmów", "filmów", "filmy", "filmów", "filmów"])


if __name__ == "__main__":
    unittest.main()
