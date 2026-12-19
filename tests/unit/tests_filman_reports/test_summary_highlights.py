"""The /filmweb summary message says only what the data supports."""

from filman_reports import summary_export
from filman_reports.summary_highlights import (
    featured_titles,
    highlights,
    message_parts,
    range_label,
    watch_next,
)


def _summary(**overrides):
    data = {
        "meta": {"participants": ["test_user_a", "test_user_b", "test_user_c"], "period": "all"},
        "basics": {"total_count": 10, "movies_count": 10, "series_count": 0},
        "ratings": {
            "rated_count": 10,
            "agreement_pct": 80.0,
            "pairwise": [
                {"user_a": "test_user_a", "user_b": "test_user_b", "rated_count": 10, "agreement_pct": 90.0},
                {"user_a": "test_user_a", "user_b": "test_user_c", "rated_count": 10, "agreement_pct": 70.0},
            ],
        },
        "profiles": {
            "test_user_a": {"mean_together": 7.5, "cinema_count": 4, "total_count": 20},
            "test_user_b": {"mean_together": 6.0, "cinema_count": 4, "total_count": 30},
            "test_user_c": {"mean_together": 7.0, "cinema_count": 0, "total_count": 40},
        },
    }
    data.update(overrides)
    return data


def test_highlights_name_the_clear_winners_and_skip_ties():
    lines = "\n".join(highlights(_summary()))

    assert "Najsurowsze oceny: **test\\_user\\_b** (średnio 6,0)" in lines
    assert "Najbliższe gusta: **test\\_user\\_a** i **test\\_user\\_b**" in lines
    assert "%" not in lines
    assert "kinie" not in lines  # two people share the top cinema count


def test_highlights_need_enough_ratings():
    assert highlights(_summary(ratings={"rated_count": 2, "pairwise": []}, profiles={})) == []


def test_a_missing_gem_is_not_replaced_under_a_false_label():
    top = [{"id": i, "title": f"T{i}", "type": "movie"} for i in (1, 2, 3)]
    summary = {"extremes": {"top_3": top, "biggest_disagreements_3": [dict(top[0], spread=0)], "hidden_gems": []}}

    assert [(item["id"], kind) for item, kind in featured_titles(summary)] == [
        (1, "top"),
        (2, "runner_up"),
        (3, "runner_up"),
    ]


def test_watch_next_skips_watched_and_unreleased_titles():
    def item(media_id, **extra):
        return {"id": media_id, "type": "movie", "title": f"T{media_id}", "year": 2020, "by_user": {}, **extra}

    summary = _summary(
        watchlist={
            "shared": [
                item(1, community_rate=9.0),
                item(2, release_date="2999-01-01"),
                item(3, community_rate=6.0, by_user={"test_user_a": {"priority": 3}}),
                item(4, community_rate=8.0),
            ]
        },
        dataset={"items": [{"id": 1, "type": "movie", "by_user": {"test_user_b": {"rate": 8}}}]},
    )

    assert [i["id"] for i in watch_next(summary)] == [3, 4]


def test_range_label():
    assert range_label({"period": "last_year", "date_from": "2025-12-19"}) == "Ostatni rok"
    assert range_label({"period": "all", "date_from": "2026-01-01", "date_to": "2026-02-28"}) == (
        "Od 01.01.2026 do 28.02.2026"
    )
    assert range_label({"period": "all"}) == "Cały okres"


def test_message_fits_the_discord_limits():
    parts = message_parts(_summary(meta={"participants": ["x" * 100, "y" * 100, "z" * 100]}, profiles={}))

    assert len(parts["title"]) <= 256
    assert all(len(value) <= 1024 for _, value in parts["fields"])


def test_stat_tiles_never_cut_their_text(tmp_path, monkeypatch):
    fitted = []
    original = summary_export._Canvas.fit

    def spy(self, text, font, max_width):
        result = original(self, text, font, max_width)
        fitted.append(result)
        return result

    monkeypatch.setattr(summary_export._Canvas, "fit", spy)
    drawn = []
    original_text = summary_export._Canvas.text_centered
    monkeypatch.setattr(
        summary_export._Canvas,
        "text_centered",
        lambda self, cx, y, text, font, fill: (drawn.append((str(text), self.text_width(str(text), font))),
                                               original_text(self, cx, y, text, font, fill))[1],
    )
    big = {"basics": {"total_count": 99999, "total_duration_minutes": 99999 * 60}, "cinema": {"shared_outing_count": 99999}}

    summary_export.export_png(big, tmp_path / "card.png")

    tiles = [(text, width) for text, width in drawn if "99999" in text or "do kina" in text or "filmów" in text]
    assert len(tiles) >= 5
    tile_width = (summary_export.WIDTH - 2 * summary_export.PAD - 32) / 3
    assert all("…" not in text and width <= tile_width - 24 for text, width in tiles)
