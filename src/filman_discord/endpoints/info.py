import logging
from datetime import datetime

import hikari
import lightbulb

from filman_discord.utils.filmweb_session import format_session_status
from filman_discord.utils.tasks_summary import format_tasks_summary, tasks_summary_embed_state
from filman_discord.utils.version import BOT_RELEASE_DATE, BOT_VERSION

info_plugin = lightbulb.Plugin("Info")


@info_plugin.command()
@lightbulb.command("info", "informacje o bocie")
@lightbulb.implements(lightbulb.SlashCommandGroup)
async def info_group(_: lightbulb.SlashContext) -> None:
    pass


@info_group.child
@lightbulb.command("basic", "podstawowe informacje o bocie")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def info_basic_command(ctx: lightbulb.SlashContext) -> None:
    embed = hikari.Embed(title="`Filman`", colour=0xFFC200, timestamp=datetime.now().astimezone())

    embed.add_field(
        name="Wersja i ostatnia aktualizacja",
        value=f"`{BOT_VERSION}` - `{BOT_RELEASE_DATE}`",
    )

    embed.add_field(
        name="Autor / Repozytorium",
        value="`@suchencjusz` · https://github.com/suchencjusz/filman2",
    )

    embed.add_field(
        name="🎬 Możliwości bota",
        value=(
            "• śledzenie obejrzanych filmów i seriali — sprawdzanie co 10 min\n"
            "• synchronizacja listy „Chcę zobaczyć” — co 30 min\n"
            "• powiadomienia o nowych ocenach i komentarzach na Discordzie\n"
            "• interaktywne raporty HTML/PNG dla 2–5 osób"
        ),
        inline=False,
    )

    embed.add_field(
        name=f"🆕 Ostatnie zmiany ({BOT_VERSION})",
        value=(
            "• `/filmweb seans`: zaznacz ➕ tytuły i zatwierdź krótką listę — losowanie, koło i turniej tylko z wybranych\n"
            "• filtry dalej zawężają wybrane; równe szanse albo ważone dopasowaniem\n"
            "• koło do 24 tytułów, turniej do 16 z wolnym losem, kopiowanie listy na Discorda"
        ),
        inline=False,
    )

    embed.set_footer(
        text=f"Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )

    await ctx.respond(embed)


@info_group.child
@lightbulb.command("database", "informacje o bazie danych")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def info_database_command(ctx: lightbulb.SlashContext) -> None:
    async with ctx.bot.d.client_session.get("http://filman_server:8000/utils/database_info") as response:
        data = await response.json()

    embed = hikari.Embed(title="`Filman`", colour=0xFFC200, timestamp=datetime.now().astimezone())

    embed.add_field(
        name="Informacje o bazie danych",
        value=f"W bazie danych znajduje się {data['users_count']} użytkowników, wszyscy obejrzeli {data['filmweb_watched_movies']} filmów oraz {data['filmweb_watched_series']} seriali, a w bazie jest zarejestrowanych {data['discord_guilds']} serwerów.",
    )

    embed.set_footer(
        text=f"Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )

    await ctx.respond(embed)


@info_group.child
@lightbulb.command("tasks", "statystyki i aktualne zadania bota")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def info_tasks_command(ctx: lightbulb.SlashContext) -> None:
    try:
        async with ctx.bot.d.client_session.get(
            "http://filman_server:8000/tasks/summary"
        ) as response:
            if not response.ok:
                raise RuntimeError(f"HTTP {response.status} {response.reason}")
            data = await response.json()
    except Exception as exc:
        logging.exception(f"Error fetching tasks summary: {exc}")
        embed = hikari.Embed(
            title="`Filman` - błąd",
            description="Nie udało się pobrać podsumowania zadań.",
            colour=0xFF0000,
            timestamp=datetime.now().astimezone(),
        )
        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )
        await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
        return

    colour, title = tasks_summary_embed_state(data)
    embed = hikari.Embed(
        title=title,
        colour=colour,
        timestamp=datetime.now().astimezone(),
    )
    for name, value in format_tasks_summary(data):
        embed.add_field(name=name, value=value, inline=False)

    embed.set_footer(
        text=f"Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )
    await ctx.respond(embed)


@info_group.child
@lightbulb.command("filmweb", "ważność sesji (tokenu) Filmweb używanej do pełnej historii ocen")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def info_filmweb_session_command(ctx: lightbulb.SlashContext) -> None:
    # The live check talks to Filmweb (a few seconds) - defer past Discord's 3s limit.
    await ctx.respond(hikari.ResponseType.DEFERRED_MESSAGE_CREATE)

    try:
        async with ctx.bot.d.client_session.get(
            "http://filman_server:8000/filmweb/session/status"
        ) as response:
            if not response.ok:
                raise RuntimeError(f"HTTP {response.status} {response.reason}")
            data = await response.json()
    except Exception as exc:
        logging.exception(f"Error fetching Filmweb session status: {exc}")
        await ctx.respond("Nie udało się sprawdzić sesji Filmweb.")
        return

    colour, title, fields = format_session_status(data)
    embed = hikari.Embed(title=title, colour=colour, timestamp=datetime.now().astimezone())
    for name, value in fields:
        embed.add_field(name=name, value=value, inline=False)
    embed.set_footer(
        text=f"Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )
    await ctx.respond(embed)


def load(bot: lightbulb.BotApp) -> None:
    bot.add_plugin(info_plugin)
