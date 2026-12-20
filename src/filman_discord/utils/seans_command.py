"""``/filmweb seans`` - pick something to watch together from the crew's watchlists.

The command answers with one self-contained HTML file (filters, genre priorities,
dice roll). Everything is computed from the local database API; Filmweb itself is
never queried. The slash command is registered in ``endpoints/filmweb.py``.
"""

import asyncio
import io
import logging
import tempfile
from datetime import datetime

import hikari
import lightbulb

from filman_discord.utils import watchlist_pick_logic
from filman_discord.utils.local_api import fetch_local_mappings, fetch_user_export

EMBED_COLOUR = 0xFFC200


def _build_embed(data: dict, stats: dict, author) -> hikari.Embed:
    participants = (data.get("meta") or {}).get("participants") or []
    lines = [
        f"**Ekipa:** {' · '.join(participants)}",
        f"**Do wyboru:** {stats['total']} ({stats['movies']} filmów, {stats['series']} seriali)",
    ]
    if len(participants) > 1:
        lines.append(f"**Na liście u wszystkich:** {stats['shared_by_all']}")
    if stats["already_seen"]:
        lines.append(f"**Ktoś już widział:** {stats['already_seen']} (ukryte, można je pokazać jako polecane)")
    if stats["unreleased"]:
        lines.append(f"**Jeszcze przed premierą:** {stats['unreleased']} (ukryte)")
    if stats["top_genres"]:
        lines.append("**Najczęstsze gatunki:** " + ", ".join(f"{name} ({count})" for name, count in stats["top_genres"]))

    embed = hikari.Embed(
        title="🎬 Seans — co oglądamy?",
        description="\n".join(lines)[:4000],
        colour=EMBED_COLOUR,
        timestamp=datetime.now().astimezone(),
    )
    embed.add_field(
        name="Jak tego użyć",
        value=(
            "Otwórz załączony plik w przeglądarce. Zaznacz, kto ogląda, klikaj gatunki i kraje (✅ → ⛔), "
            "ustaw czas, a potem 🎲 Losuj, 🎡 koło albo ⚔️ turniej. Chcecie wybierać tylko z kilku? "
            "Zaznaczcie je ➕ i kliknijcie ✅ Zatwierdź wybór. Plik działa lokalnie, nic nie wysyła."
        ),
        inline=False,
    )
    embed.set_footer(text=f"Requested by {author}", icon=author.display_avatar_url)
    return embed


async def run_seans(ctx: lightbulb.SlashContext, selected: list[str | None]) -> None:
    """Answer the command; ``selected`` are the friends picked in the options."""
    from pathlib import Path

    from filman_reports.seans_export import export_seans_html
    from filman_reports.seans_service import build_seans_data, summarize_seans

    ephemeral = hikari.MessageFlag.EPHEMERAL
    client_session = getattr(getattr(ctx.bot, "d", None), "client_session", None)
    try:
        mappings = await fetch_local_mappings(client_session)
        participants = watchlist_pick_logic.resolve_participants(
            ctx.author.id, selected, mappings
        )
    except watchlist_pick_logic.WatchlistPickError as exc:
        await ctx.respond(str(exc), flags=ephemeral)
        return

    await ctx.respond("Przygotowuję seans...")

    exports: dict[str, dict] = {}
    failures: list[str] = []
    for mapping in participants:
        login = str(mapping.get("filmweb_id") or "")
        try:
            exports[login] = await fetch_user_export(client_session, mapping)
        except watchlist_pick_logic.WatchlistPickError as exc:
            failures.append(str(exc))
        except Exception:
            logging.exception("Failed to load seans data for %s", login)
            failures.append(f"Nie udało się pobrać danych {login}.")

    if failures:
        # A picker built from a partial crew would quietly ignore someone's list.
        await ctx.edit_last_response(content="\n".join(failures))
        return

    data = await asyncio.to_thread(build_seans_data, exports)
    if not data["candidates"]:
        await ctx.edit_last_response(
            content="Na watchlistach tej ekipy nie ma jeszcze żadnych tytułów. Dodaj coś na Filmwebie i spróbuj ponownie."
        )
        return

    stats = summarize_seans(data)
    with tempfile.TemporaryDirectory() as tmp:
        path = await asyncio.to_thread(export_seans_html, data, Path(tmp))
        payload = io.BytesIO(path.read_bytes())
        name = path.name

    await ctx.edit_last_response(
        content=None,
        embed=_build_embed(data, stats, ctx.author),
        attachments=[hikari.Bytes(payload, name)],
    )
