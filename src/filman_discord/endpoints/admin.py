import logging
import os
from datetime import datetime

import hikari
import lightbulb

from filman_discord.utils.filmweb_session import format_session_status, is_cookie_admin

INTERNAL_TOKEN = os.environ.get("FILMAN_INTERNAL_TOKEN", "").strip()

admin_plugin = lightbulb.Plugin("Admin")


@admin_plugin.command
@lightbulb.command("admin", "Komendy administratora bota")
@lightbulb.implements(lightbulb.SlashCommandGroup)
async def admin_group(_: lightbulb.SlashContext) -> None:
    pass


@admin_group.child
@lightbulb.option("ciastka", "wklej ciastka filmweb.pl (JSON z DevTools, nagłówek Cookie albo samo _artuser_prm)", type=str, required=True)
@lightbulb.command("filmweb_cookies", "ustaw sesję Filmweb dla pełnej historii ocen", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def filmweb_cookies_subcommand(ctx: lightbulb.SlashContext, ciastka: str) -> None:
    # Everything here is ephemeral: the cookies must never be visible in the channel.
    ephemeral = hikari.MessageFlag.EPHEMERAL

    if not is_cookie_admin(ctx.author.id):
        await ctx.respond("Ta komenda jest dostępna tylko dla administratora bota.", flags=ephemeral)
        return

    if not INTERNAL_TOKEN:
        await ctx.respond("Brak `FILMAN_INTERNAL_TOKEN` w konfiguracji bota.", flags=ephemeral)
        return

    await ctx.respond(hikari.ResponseType.DEFERRED_MESSAGE_CREATE, flags=ephemeral)

    try:
        async with ctx.bot.d.client_session.post(
            "http://filman_server:8000/filmweb/session/cookie",
            json={"cookies": ciastka},
            headers={"X-Filman-Internal-Token": INTERNAL_TOKEN},
        ) as response:
            status = response.status
            data = await response.json() if response.ok else None
    except Exception as exc:
        # Never log the exception text: it could carry the request body.
        logging.error(f"Error storing Filmweb cookies: {exc.__class__.__name__}")
        await ctx.respond("Nie udało się połączyć z serwerem.", flags=ephemeral)
        return

    if status == 422:
        await ctx.respond(
            "Nie znalazłem ciastka `_artuser_prm` we wklejonym tekście. Nic nie zapisano.", flags=ephemeral
        )
        return
    if data is None:
        await ctx.respond(f"Serwer odrzucił ciastka (HTTP {status}). Nic nie zapisano.", flags=ephemeral)
        return

    colour, title, fields = format_session_status(data)
    embed = hikari.Embed(
        title=f"Zapisano ciastko · {title}",
        colour=colour,
        timestamp=datetime.now().astimezone(),
    )
    for name, value in fields:
        embed.add_field(name=name, value=value, inline=False)
    await ctx.respond(embed, flags=ephemeral)


def load(bot: lightbulb.BotApp) -> None:
    bot.add_plugin(admin_plugin)
