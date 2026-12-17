"""Unit tests for the pure watchlist-pick logic used by ``/filmweb pick``."""

import random
import unittest

from filman_discord.utils.watchlist_pick_logic import (
    ParticipantWatchlist,
    WatchlistEntry,
    WatchlistPickError,
    build_genre_autocomplete,
    build_user_autocomplete,
    filmweb_url,
    pick_candidates,
    required_coverage,
    resolve_participants,
    watchlist_from_export,
    watchlist_from_watchlist_rows,
)


def _item(
    media_id: int,
    title: str,
    media_type: str = "movie",
    year: int | None = 2020,
    duration: int | None = 100,
    genres: tuple[str, ...] = (),
    priority: int | None = None,
) -> WatchlistEntry:
    return WatchlistEntry(
        id=media_id,
        title=title,
        media_type=media_type,
        year=year,
        duration_minutes=duration,
        genres=genres,
        priority=priority,
    )


def _participant(login: str, items: list[WatchlistEntry], watched: set | None = None) -> ParticipantWatchlist:
    return ParticipantWatchlist(login=login, items=list(items), watched=set(watched or set()))


class TestParticipantResolution(unittest.TestCase):
    def setUp(self) -> None:
        self.mappings = [
            {"user_id": 1, "discord_id": 100, "filmweb_id": "ania"},
            {"user_id": 2, "discord_id": 200, "filmweb_id": "janek"},
            {"user_id": 3, "discord_id": 300, "filmweb_id": "piotr"},
        ]

    def test_author_is_always_first_and_strings_resolve(self) -> None:
        resolved = resolve_participants(100, ["<@200>", "piotr"], self.mappings)
        self.assertEqual([row["filmweb_id"] for row in resolved], ["ania", "janek", "piotr"])

    def test_author_can_be_added_via_login_but_is_rejected(self) -> None:
        with self.assertRaises(WatchlistPickError):
            resolve_participants(100, ["ania"], self.mappings)

    def test_unknown_user_raises(self) -> None:
        with self.assertRaises(WatchlistPickError):
            resolve_participants(100, ["nieznany"], self.mappings)

    def test_missing_author_mapping_raises(self) -> None:
        with self.assertRaises(WatchlistPickError):
            resolve_participants(999, [], self.mappings)

    def test_duplicate_optional_users_are_deduplicated(self) -> None:
        resolved = resolve_participants(100, ["janek", "<@200>", "JANEK"], self.mappings)
        self.assertEqual([row["filmweb_id"] for row in resolved], ["ania", "janek"])

    def test_autocomplete_helpers(self) -> None:
        users = build_user_autocomplete(self.mappings, "jan")
        self.assertEqual(users, [{"name": "janek · @200", "value": "janek"}])
        genres = build_genre_autocomplete(["Komedia", "Dramat"], "kom")
        self.assertEqual(genres, [{"name": "Komedia", "value": "Komedia"}])


class TestWatchlistPickCandidates(unittest.TestCase):
    def test_required_coverage_translation(self) -> None:
        self.assertEqual(required_coverage(None, 4), 4)
        self.assertEqual(required_coverage(3, 4), 3)
        self.assertEqual(required_coverage(9, 4), 4)
        self.assertEqual(required_coverage(1, 4), 1)

    def test_no_arguments_author_only_uses_author_watchlist(self) -> None:
        author = _participant(
            "ania",
            [
                _item(1, "Niski priorytet", priority=1),
                _item(2, "Wysoki priorytet", priority=5),
                _item(3, "Już obejrzany", priority=5),
            ],
            watched={("movie", 3)},
        )
        picks = pick_candidates([author], rng=random.Random(1))
        self.assertEqual([pick.title for pick in picks], ["Wysoki priorytet", "Niski priorytet"])
        self.assertEqual(picks[0].coverage_text, "1/1 osób")

    def test_min_osob_three_of_four_and_default_all(self) -> None:
        participants = [
            _participant("a", [_item(1, "Czwórka"), _item(2, "Trójka"), _item(3, "Dwójka")]),
            _participant("b", [_item(1, "Czwórka"), _item(2, "Trójka"), _item(3, "Dwójka")]),
            _participant("c", [_item(1, "Czwórka"), _item(2, "Trójka")]),
            _participant("d", [_item(1, "Czwórka")]),
        ]
        loose = pick_candidates(participants, min_osob=3, limit=5, rng=random.Random(0))
        self.assertEqual([pick.title for pick in loose], ["Czwórka", "Trójka"])
        strict = pick_candidates(participants, min_osob=None, limit=5, rng=random.Random(0))
        self.assertEqual([pick.title for pick in strict], ["Czwórka"])
        oversized = pick_candidates(participants, min_osob=9, limit=5, rng=random.Random(0))

    def test_watched_titles_are_excluded_for_any_participant(self) -> None:
        participants = [
            _participant("a", [_item(1, "Wspólny")]),
            _participant("b", [_item(1, "Wspólny")], watched={("movie", 1)}),
        ]
        self.assertEqual(pick_candidates(participants, rng=random.Random(0)), [])

    def test_filters_type_genre_and_duration(self) -> None:
        participants = [
            _participant(
                "a",
                [
                    _item(1, "Komedia filmowa", "movie", duration=90, genres=("Komedia",)),
                    _item(2, "Komedia serialowa", "series", duration=30, genres=("Komedia",)),
                    _item(3, "Dramat filmowy", "movie", duration=150, genres=("Dramat",)),
                    _item(4, "Komedia bez czasu", "movie", duration=None, genres=("Komedia",)),
                ],
            )
        ]
        picks = pick_candidates(
            participants,
            typ="Filmy",
            gatunek="Komedia",
            max_czas_min=120,
            limit=10,
            rng=random.Random(0),
        )
        self.assertEqual([pick.title for pick in picks], ["Komedia filmowa"])

    def test_multi_genre_filter_prefers_titles_matching_all(self) -> None:
        participants = [
            _participant(
                "a",
                [
                    _item(1, "Dramat i Sci-Fi", genres=("Dramat", "Sci-Fi")),
                    _item(2, "Tylko dramat", genres=("Dramat",)),
                    _item(3, "Tylko komedia", genres=("Komedia",)),
                ],
            )
        ]
        picks = pick_candidates(participants, gatunek="Dramat, Sci-Fi", limit=10, rng=random.Random(0))
        self.assertEqual([pick.title for pick in picks], ["Dramat i Sci-Fi", "Tylko dramat"])
        self.assertEqual(picks[0].genre_match_count, 2)
        self.assertEqual(picks[1].genre_match_count, 1)

    def test_genre_autocomplete_continues_after_comma(self) -> None:
        choices = build_genre_autocomplete(["Dramat", "Sci-Fi", "Komedia"], "Dramat, Sc")
        self.assertEqual(choices, [{"name": "Sci-Fi", "value": "Dramat, Sci-Fi"}])

    def test_sorting_by_coverage_then_priority(self) -> None:
        participants = [
            _participant(
                "a",
                [
                    _item(1, "Czwórka niska", priority=1),
                    _item(2, "Czwórka wysoka", priority=5),
                    _item(3, "Trójka", priority=5),
                ],
            ),
            _participant(
                "b",
                [
                    _item(1, "Czwórka niska", priority=1),
                    _item(2, "Czwórka wysoka", priority=5),
                    _item(3, "Trójka", priority=5),
                ],
            ),
            _participant(
                "c",
                [
                    _item(1, "Czwórka niska", priority=1),
                    _item(2, "Czwórka wysoka", priority=5),
                    _item(3, "Trójka", priority=5),
                ],
            ),
            _participant("d", [_item(1, "Czwórka niska", priority=1), _item(2, "Czwórka wysoka", priority=5)]),
        ]
        picks = pick_candidates(participants, min_osob=3, limit=10, rng=random.Random(3))
        self.assertEqual(picks[0].title, "Czwórka wysoka")
        self.assertEqual(picks[0].coverage_text, "4/4 osób")
        self.assertEqual(picks[1].title, "Czwórka niska")
        self.assertEqual(picks[2].title, "Trójka")

    def test_exclude_ids_supports_reroll(self) -> None:
        participants = [_participant("a", [_item(1, "A"), _item(2, "B")])]
        picks = pick_candidates(participants, exclude_ids=[1], rng=random.Random(0))
        self.assertEqual([pick.title for pick in picks], ["B"])

    def test_candidate_url_and_coverage_properties(self) -> None:
        participants = [_participant("a", [_item(7, "Diuna", "movie", year=2021, priority=4)])]
        pick = pick_candidates(participants, rng=random.Random(0))[0]
        self.assertEqual(pick.url, "https://www.filmweb.pl/film/diuna-2021-7")
        self.assertEqual(pick.coverage_pct, 100.0)
        self.assertEqual(pick.users, (("a", 4),))
        self.assertEqual(filmweb_url("series", "Dark", 2017, 12), "https://www.filmweb.pl/serial/dark-2017-12")


class TestWatchlistParsing(unittest.TestCase):
    def test_export_payload_parsing_with_grouped_tags(self) -> None:
        payload = {
            "watchlist": [
                {
                    "id": 10,
                    "title": "Czekamy",
                    "media_type": "film",
                    "year": 2025,
                    "duration": 120,
                    "priority": 9,
                    "poster_url": "/x/$.jpg",
                    "synopsis": "Krótki opis fabuły.",
                    "tags": {"genres": ["Sci-Fi", "Dramat"]},
                }
            ],
            "movies": [{"id": 10, "title": "Czekamy"}],
            "items": [{"id": 99, "type": "movie"}],
        }
        participant = watchlist_from_export(payload, "ania", discord_id=123)
        self.assertEqual(participant.login, "ania")
        self.assertEqual(participant.discord_id, 123)
        self.assertEqual(len(participant.items), 1)
        self.assertEqual(participant.items[0].genres, ("Sci-Fi", "Dramat"))
        self.assertEqual(participant.items[0].synopsis, "Krótki opis fabuły.")
        self.assertEqual(participant.items[0].priority, 5)  # clamped to 1-5
        self.assertTrue(participant.items[0].poster_url.startswith("https://fwcdn.pl/fpo/"))
        self.assertIn(("movie", 10), participant.watched)
        self.assertIn(("movie", 99), participant.watched)

    def test_watchlist_rows_with_nested_media(self) -> None:
        rows = [
            {
                "id_media": 5,
                "priority": 2,
                "media": {
                    "id": 5,
                    "title": "Serial",
                    "media_type": "serial",
                    "year": 2022,
                    "duration": 45,
                    "tags": [{"type": "genre", "name": "Thriller"}],
                },
            }
        ]
        participant = watchlist_from_watchlist_rows(rows, "piotr")
        self.assertEqual(participant.items[0].media_type, "series")
        self.assertEqual(participant.items[0].genres, ("Thriller",))
        self.assertEqual(participant.items[0].priority, 2)


if __name__ == "__main__":
    unittest.main()
