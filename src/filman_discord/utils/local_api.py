"""Small helpers for reading the local ``filman_server`` API from Discord commands.

Kept free of hikari/lightbulb so it can be imported (and tested) anywhere. All
calls go to the local database API, never to Filmweb itself.
"""

from __future__ import annotations

from typing import Any

from filman_discord.utils.watchlist_pick_logic import WatchlistPickError

LOCAL_API = "http://filman_server:8000"


async def fetch_local_mappings(client_session) -> list[dict]:
    """Return every Discord <-> Filmweb mapping known to the server."""
    if client_session is None:
        raise WatchlistPickError("Brak połączenia z lokalnym API.")
    async with client_session.get(f"{LOCAL_API}/filmweb/user/mappings") as resp:
        if not resp.ok:
            raise WatchlistPickError(f"Nie udało się pobrać listy użytkowników (HTTP {resp.status}).")
        data = await resp.json()
        return data if isinstance(data, list) else []


def _watchlist_rows_to_export(rows: list[Any]) -> dict[str, Any]:
    """Shape ``GET /filmweb/watchlist/{id}`` rows like an export payload (no watched titles)."""
    watchlist: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        media = row.get("media") if isinstance(row.get("media"), dict) else {}
        merged = {**media, "id": row.get("id_media") or media.get("id") or row.get("id")}
        merged["priority"] = row.get("priority")
        merged["date"] = row.get("date")
        watchlist.append(merged)
    return {"movies": [], "series": [], "watchlist": watchlist}


async def fetch_user_export(client_session, mapping: dict) -> dict[str, Any]:
    """Load a user's watched titles + watchlist as an export-shaped dictionary.

    A user without any watched title gets HTTP 404 from the export endpoint but
    may still have a watchlist, so fall back to the plain watchlist route.
    """
    login = str(mapping.get("filmweb_id") or "")
    discord_id = mapping.get("discord_id")
    params: dict[str, object] = {"discord_id": discord_id} if discord_id else {"filmweb_id": login}
    async with client_session.get(f"{LOCAL_API}/filmweb/user/watched/export", params=params) as resp:
        if resp.ok:
            return await resp.json()
        if resp.status != 404:
            raise WatchlistPickError(f"Nie udało się pobrać danych {login} (HTTP {resp.status}).")

    async with client_session.get(f"{LOCAL_API}/filmweb/watchlist/{login}") as resp:
        if resp.ok:
            rows = await resp.json()
            return _watchlist_rows_to_export(rows if isinstance(rows, list) else [])
        if resp.status == 404:
            return {"movies": [], "series": [], "watchlist": []}
        raise WatchlistPickError(f"Nie udało się pobrać watchlisty {login} (HTTP {resp.status}).")
