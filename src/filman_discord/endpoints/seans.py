"""``/seans`` - pick something to watch together from the crew's watchlists.

The command answers with one self-contained HTML file (filters, genre priorities,
dice roll). Everything is computed from the local database API; Filmweb itself is
never queried.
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

seans_plugin = lightbulb.Plugin("Seans")

EMBED_COLOUR = 0xF59E0B


def _interaction_client_session(interaction):
    app_data = getattr(getattr(interaction, "app", None), "d", None)
    return getattr(app_data, "client_session", None)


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
            "Otwórz załączony plik w przeglądarce. Klikaj gatunki (✅ chcę → ⛔ nie), ustaw ich kolejność, "
            "czas, ocenę i rok, a potem 🎲 Losuj. Plik działa lokalnie, nic nie wysyła."
        ),
        inline=False,
    )
    embed.set_footer(text=f"Requested by {author}", icon=author.display_avatar_url)
    return embed


@seans_plugin.command
@lightbulb.option(
    "user_4",
    "Znajomy do seansu (opcjonalnie — Ty jesteś dodany automatycznie)",
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.option(
    "user_3",
    "Znajomy do seansu (opcjonalnie — Ty jesteś dodany automatycznie)",
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.option(
    "user_2",
    "Znajomy do seansu (opcjonalnie — Ty jesteś dodany automatycznie)",
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.option(
    "user_1",
    "Znajomy do seansu (opcjonalnie — Ty jesteś dodany automatycznie)",
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.command(
    "seans",
    "wybierz film lub serial z watchlist ekipy (plik HTML z filtrami i losowaniem)",
    pass_options=True,
)
@lightbulb.implements(lightbulb.SlashCommand)
async def seans_command(
    ctx: lightbulb.SlashContext,
    user_1: str | None = None,
    user_2: str | None = None,
    user_3: str | None = None,
    user_4: str | None = None,
) -> None:
    from pathlib import Path

    from filman_reports.seans_export import export_seans_html
    from filman_reports.seans_service import build_seans_data, summarize_seans

    ephemeral = hikari.MessageFlag.EPHEMERAL
    client_session = getattr(getattr(ctx.bot, "d", None), "client_session", None)
    try:
        mappings = await fetch_local_mappings(client_session)
        participants = watchlist_pick_logic.resolve_participants(
            ctx.author.id, [user_1, user_2, user_3, user_4], mappings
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


@seans_command.autocomplete("user_1", "user_2", "user_3", "user_4")
async def _seans_user_autocomplete(option, interaction):
    try:
        mappings = await fetch_local_mappings(_interaction_client_session(interaction))
    except Exception:
        return []
    choices = watchlist_pick_logic.build_user_autocomplete(mappings, str(option.value or ""))
    return [
        hikari.impl.AutocompleteChoiceBuilder(name=choice["name"], value=choice["value"])
        for choice in choices
    ]


def load(bot: lightbulb.BotApp) -> None:
    bot.add_plugin(seans_plugin)
