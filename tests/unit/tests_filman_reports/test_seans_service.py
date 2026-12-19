import unittest
from datetime import datetime

from filman_reports.seans_service import build_seans_data, summarize_seans


def media(media_id, title, media_type="film", **extra):
    row = {"id": media_id, "media_type": media_type, "title": title, **extra}
    return row


def export(watchlist=(), movies=(), series=()):
    return {"watchlist": list(watchlist), "movies": list(movies), "series": list(series)}


class BuildSeansDataTests(unittest.TestCase):
    def test_union_of_watchlists_with_who_wants_what(self):
        data = build_seans_data(
            {
                "test_user_a": export([media(1, "Beta", priority=3, date="2026-01-05"), media(2, "Alfa", priority=1)]),
                "test_user_b": export([media(1, "Beta", priority=2)]),
            }
        )
        self.assertEqual([c["title"] for c in data["candidates"]], ["Alfa", "Beta"])  # sorted by title
        beta = data["candidates"][1]
        self.assertEqual(
            beta["wanted_by"],
            [
                {"user": "test_user_a", "priority": 3, "since": "2026-01-05"},
                {"user": "test_user_b", "priority": 2, "since": None},
            ],
        )
        self.assertEqual(data["meta"]["watchlist_counts"], {"test_user_a": 2, "test_user_b": 1})
        self.assertEqual(data["meta"]["candidate_count"], 2)

    def test_movie_and_series_with_the_same_id_stay_separate(self):
        data = build_seans_data(
            {"test_user_a": export([media(7, "Film", "film"), media(7, "Serial", "serial")])}
        )
        self.assertEqual({(c["type"], c["title"]) for c in data["candidates"]}, {("movie", "Film"), ("series", "Serial")})
        series = next(c for c in data["candidates"] if c["type"] == "series")
        self.assertTrue(series["url"].startswith("https://www.filmweb.pl/serial/serial-"))

    def test_seen_by_lists_who_watched_it_and_their_rate(self):
        data = build_seans_data(
            {
                "test_user_a": export([media(1, "Wspólny")], movies=[media(2, "Inny", user_rate=9)]),
                "test_user_b": export(
                    [media(2, "Inny")],
                    movies=[media(1, "Wspólny", user_rate=0)],  # 0 = seen but not rated
                ),
            }
        )
        by_title = {c["title"]: c for c in data["candidates"]}
        self.assertEqual(by_title["Wspólny"]["seen_by"], [{"user": "test_user_b", "rate": None}])
        self.assertEqual(by_title["Inny"]["seen_by"], [{"user": "test_user_a", "rate": 9}])

    def test_series_watched_matches_series_candidates(self):
        data = build_seans_data(
            {
                "test_user_a": export(series=[media(5, "Serial", "serial", user_rate=7)]),
                "test_user_b": export([media(5, "Serial", "serial")]),
            }
        )
        self.assertEqual(data["candidates"][0]["seen_by"], [{"user": "test_user_a", "rate": 7}])

    def test_metadata_gaps_are_filled_from_another_list(self):
        data = build_seans_data(
            {
                "test_user_a": export([{"id": 1, "media_type": "film"}]),  # crawler has not fetched details yet
                "test_user_b": export(
                    [media(1, "Z metadanymi", year=2020, duration=101, community_rate=7.4, community_votes=1200,
                           tags={"genres": ["Dramat"], "countries": ["Polska"]})]
                ),
            }
        )
        candidate = data["candidates"][0]
        self.assertEqual(candidate["title"], "Z metadanymi")
        self.assertEqual((candidate["year"], candidate["duration"], candidate["community_rate"]), (2020, 101, 7.4))
        self.assertEqual(candidate["genres"], ["Dramat"])
        self.assertIn("z-metadanymi-2020-1", candidate["url"])
        self.assertEqual(len(candidate["wanted_by"]), 2)

    def test_title_without_any_metadata_still_listed(self):
        data = build_seans_data({"test_user_a": export([{"id": 9, "media_type": "film"}])})
        candidate = data["candidates"][0]
        self.assertEqual(candidate["title"], "(brak tytułu)")
        self.assertIsNone(candidate["duration"])
        self.assertIsNone(candidate["community_rate"])
        self.assertEqual(candidate["genres"], [])

    def test_same_title_twice_on_one_list_counts_once(self):
        data = build_seans_data({"test_user_a": export([media(1, "A"), media(1, "A")])})
        self.assertEqual(len(data["candidates"][0]["wanted_by"]), 1)
        self.assertEqual(data["meta"]["watchlist_counts"]["test_user_a"], 1)

    def test_vocabularies_count_titles_not_repetitions_and_sort_by_popularity(self):
        data = build_seans_data(
            {
                "test_user_a": export(
                    [
                        media(1, "A", tags={"genres": ["Dramat", "Komedia"], "countries": ["USA"]}),
                        media(2, "B", tags={"genres": ["Dramat"], "countries": ["USA", "Polska"]}),
                    ]
                ),
                "test_user_b": export([media(1, "A", tags={"genres": ["Dramat"]})]),  # same title, not counted twice
            }
        )
        self.assertEqual(data["genres"], [{"name": "Dramat", "count": 2}, {"name": "Komedia", "count": 1}])
        self.assertEqual(data["countries"], [{"name": "USA", "count": 2}, {"name": "Polska", "count": 1}])

    def test_people_and_text_fields_are_trimmed(self):
        data = build_seans_data(
            {
                "test_user_a": export(
                    [
                        media(
                            1, "A", synopsis="x " * 400,
                            tags={"directors": ["R1", "R2", "R3", "R4"], "actors": ["A1", "A2", "A3", "A4", "A5"]},
                        )
                    ]
                )
            }
        )
        candidate = data["candidates"][0]
        self.assertEqual(len(candidate["directors"]), 3)
        self.assertEqual(len(candidate["actors"]), 4)
        self.assertLessEqual(len(candidate["synopsis"]), 320)
        self.assertTrue(candidate["synopsis"].endswith("…"))

    def test_max_priority_follows_the_data(self):
        low = build_seans_data({"test_user_a": export([media(1, "A", priority=2)])})
        high = build_seans_data({"test_user_a": export([media(1, "A", priority=5)])})
        self.assertEqual(low["meta"]["max_priority"], 3)
        self.assertEqual(high["meta"]["max_priority"], 5)

    def test_poster_is_normalised_to_a_full_url(self):
        data = build_seans_data({"test_user_a": export([media(1, "A", poster_url="/12/34/56/abc.$.jpg")])})
        self.assertEqual(data["candidates"][0]["poster_url"], "https://fwcdn.pl/fpo/12/34/56/abc.8.webp")

    def test_watchlist_may_be_wrapped_in_a_dict(self):
        data = build_seans_data({"test_user_a": {"watchlist": {"items": [media(1, "A")]}, "movies": []}})
        self.assertEqual(len(data["candidates"]), 1)

    def test_empty_and_malformed_input_is_safe(self):
        data = build_seans_data(
            {
                "test_user_a": {},
                "test_user_b": {"watchlist": [None, "x", {"title": "no id"}], "movies": [None, {"title": "no id"}]},
            },
            now=datetime(2026, 12, 18, 10, 0, 0),
        )
        self.assertEqual(data["candidates"], [])
        self.assertEqual(data["genres"], [])
        self.assertEqual(data["meta"]["generated_at"], "2026-12-18T10:00:00")
        self.assertEqual(data["meta"]["watchlist_counts"], {"test_user_a": 0, "test_user_b": 0})


class TasteProfileTests(unittest.TestCase):
    def test_means_per_genre_and_overall(self):
        horror = {"tags": {"genres": ["Horror"]}}
        data = build_seans_data(
            {
                "test_user_a": export(
                    movies=[
                        media(1, "A", user_rate=3, **horror),
                        media(2, "B", user_rate=5, **horror),
                        media(3, "C", user_rate=9, tags={"genres": ["Dramat", "Horror"]}),
                        media(4, "D", user_rate=0, **horror),  # unrated: no information
                    ],
                    series=[media(5, "E", "serial", user_rate=8, tags={"genres": ["Dramat"]})],
                )
            }
        )
        taste = data["taste"]["test_user_a"]
        self.assertEqual(taste["rated"], 4)
        self.assertEqual(taste["overall"], 6.25)  # (3 + 5 + 9 + 8) / 4
        self.assertEqual(taste["genres"]["Horror"], [5.67, 3])
        self.assertEqual(taste["genres"]["Dramat"], [8.5, 2])

    def test_a_genre_repeated_on_one_title_counts_once(self):
        data = build_seans_data(
            {"test_user_a": export(movies=[media(1, "A", user_rate=4, tags=[{"type": "genre", "name": "X"}] * 2)])}
        )
        self.assertEqual(data["taste"]["test_user_a"]["genres"]["X"], [4.0, 1])

    def test_nobody_rated_anything(self):
        data = build_seans_data({"test_user_a": export(movies=[media(1, "A")]), "test_user_b": {}})
        for user in ("test_user_a", "test_user_b"):
            self.assertEqual(data["taste"][user], {"overall": None, "rated": 0, "genres": {}})


class SummarizeSeansTests(unittest.TestCase):
    def test_headline_numbers(self):
        data = build_seans_data(
            {
                "test_user_a": export(
                    [
                        media(1, "A", tags={"genres": ["Dramat"]}),
                        media(2, "B", "serial", tags={"genres": ["Dramat", "Komedia"]}),
                        media(3, "C"),
                    ]
                ),
                "test_user_b": export([media(1, "A")], movies=[media(3, "C", user_rate=8)]),
            }
        )
        stats = summarize_seans(data)
        self.assertEqual((stats["total"], stats["movies"], stats["series"]), (3, 2, 1))
        self.assertEqual(stats["shared_by_all"], 1)  # only "A" is on both lists
        self.assertEqual(stats["already_seen"], 1)  # "C" was watched by test_user_b
        self.assertEqual(stats["top_genres"][0], ("Dramat", 2))

    def test_single_person_has_no_shared_titles(self):
        data = build_seans_data({"test_user_a": export([media(1, "A")])})
        self.assertEqual(summarize_seans(data)["shared_by_all"], 0)


if __name__ == "__main__":
    unittest.main()
