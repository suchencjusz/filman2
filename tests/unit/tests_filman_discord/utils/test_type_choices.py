"""``typ = Wszystkie`` in ``/filmweb last10`` and ``/filmweb w2s``."""

import asyncio
from types import SimpleNamespace

from filman_discord.utils import filmweb_w2s_logic as w2s
from filman_discord.utils.filmweb_last10_logic import last10


def test_mixed_last10_links_every_row_to_its_own_kind():
    rows = [
        {"date": "2026-01-02T10:00:00", "rate": 7, "media": {"id": 1, "title": "A", "year": 2020, "media_type": "movie"}},
        {"date": "2026-01-03T10:00:00", "rate": 8, "media": {"id": 2, "title": "B", "year": 2021, "media_type": "series"}},
    ]

    text = last10(rows, "film")

    assert "/film/x-1-1)" in text
    assert "/serial/x-1-2)" in text
    assert text.index("[B]") < text.index("[A]")  # newest first


def _users():
    return [SimpleNamespace(id=1, mention="<@1>"), SimpleNamespace(id=2, mention="<@2>")]


def _fake_filmweb(monkeypatch, lists):
    async def fake_id(user):
        return f"test_user_{user.id}"

    async def fake_watchlist(filmweb_id, media_type):
        return [{"entity": media_id} for media_id in lists.get((filmweb_id, media_type.value), [])]

    monkeypatch.setattr(w2s, "fetch_filmweb_id", fake_id)
    async def released(media_id):
        return False

    monkeypatch.setattr(w2s, "fetch_media_to_watch", fake_watchlist)
    monkeypatch.setattr(w2s, "fetch_unreleased", released)


def test_same_id_as_film_and_series_is_not_a_common_title(monkeypatch):
    _fake_filmweb(monkeypatch, {("test_user_1", "film"): [5], ("test_user_2", "serial"): [5]})

    result = asyncio.run(w2s.process_media(_users(), True))

    assert result == "Brak wspólnych filmów ani seriali."


def test_both_kinds_are_drawn_from(monkeypatch):
    _fake_filmweb(monkeypatch, {("test_user_1", "serial"): [9], ("test_user_2", "serial"): [9]})

    result = asyncio.run(w2s.process_media(_users(), True))

    assert result.startswith("https://www.filmweb.pl/serial/x-1-9 z listy ")


def test_single_kind_message(monkeypatch):
    _fake_filmweb(monkeypatch, {})

    result = asyncio.run(w2s.process_media(_users(), False, media_types=[w2s.MediaType.SERIAL]))

    assert result == "Brak seriali do obejrzenia."
