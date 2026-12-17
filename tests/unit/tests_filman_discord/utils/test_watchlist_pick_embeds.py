"""Optional embed-layout tests for ``/filmweb pick``.

The lightweight project test environment does not install hikari/lightbulb, so
these tests are skipped there and run in the container/CI dependency set.
"""

import unittest

try:
    import hikari  # noqa: F401

    from filman_discord.endpoints import filmweb
    from filman_discord.utils.watchlist_pick_logic import PickCandidate

    HIKARI_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on the test environment
    HIKARI_AVAILABLE = False


@unittest.skipUnless(HIKARI_AVAILABLE, "hikari/lightbulb not installed")
class TestPickEmbeds(unittest.TestCase):
    def _session(self) -> dict:
        pick = PickCandidate(
            id=1,
            title="Diuna",
            media_type="movie",
            year=2021,
            duration_minutes=155,
            genres=("Sci-Fi", "Dramat"),
            poster_url="https://fwcdn.pl/poster.webp",
            community_rate=8.2,
            synopsis="Paul Atryda trafia na Arrakis, gdzie splatają się losy imperium i pustyni.",
            matched_genres=("Sci-Fi",),
            coverage=2,
            total=3,
            users=(("ania", 5), ("janek", 3)),
            priority_sum=8,
            priority_avg=4.0,
        )
        picks = [pick]
        for index, title in enumerate(("Diuna 2", "Diuna 3"), start=2):
            picks.append(PickCandidate(
                id=index,
                title=title,
                media_type="movie",
                year=2022,
                duration_minutes=120,
                genres=("Sci-Fi",),
                poster_url=None,
                community_rate=7.0,
                synopsis=None,
                matched_genres=("Sci-Fi",),
                coverage=2,
                total=3,
                users=(("ania", 4), ("janek", 3)),
                priority_sum=7,
                priority_avg=3.5,
            ))
        return {
            "picks": picks,
            "participants": [{"login": "ania"}, {"login": "janek"}, {"login": "piotr"}],
            "required": 2,
            "typ": "Wszystkie",
            "genres": ["Sci-Fi"],
            "max_czas_min": None,
            "author_name": "tester",
        }

    def test_four_embeds_header_and_movie_details(self) -> None:
        embeds = filmweb._pick_embeds(self._session())
        self.assertEqual(len(embeds), 4)  # header + 3 movie embeds
        self.assertEqual(embeds[0].title, "🎬 Watchlist pick")
        movie = embeds[1]
        self.assertEqual(movie.title, "Diuna")
        self.assertEqual(movie.url, "https://www.filmweb.pl/film/diuna-2021-1")
        self.assertEqual(movie.description, "Paul Atryda trafia na Arrakis, gdzie splatają się losy imperium i pustyni.")
        self.assertEqual(movie.thumbnail.url, "https://fwcdn.pl/poster.webp")
        self.assertTrue(any("2/3 osób" in field.value for field in movie.fields))

    def test_genre_select_and_author_reroll_components(self) -> None:
        class FakeRest:
            def build_message_action_row(self):
                return filmweb.hikari.impl.MessageActionRowBuilder()

        components = filmweb._pick_components(FakeRest(), "abc", self._session() | {"genre_options": ["Dramat", "Sci-Fi"]})
        self.assertEqual(len(components), 2)
        select = components[0].components[0]
        self.assertLessEqual(select.max_values, 5)
        self.assertEqual([option.value for option in select.options], ["Dramat", "Sci-Fi"])
        self.assertEqual(components[1].components[0].custom_id, "wlpick:reroll:abc")


if __name__ == "__main__":
    unittest.main()