import logging
from datetime import datetime

import hikari
import lightbulb

from filman_discord.utils.tasks_summary import format_tasks_summary, tasks_summary_embed_state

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
        value="`1.1.11` - `2026-11-29`",
    )

    embed.add_field(
        name="Autor",
        value="`@suchencjusz`",
    )

    embed.add_field(
        name="Repozytorium",
        value="https://github.com/suchencjusz/filman2",
    )

    embed.add_field(
        name="Ostatnie zmiany (1.1.11)",
        value="w ostatniej aktualizacji dodano/zmieniono:\n",
    )

    embed.add_field(
        name="🧑‍🤝‍🧑 N-osobowy silnik podsumowań",
        value="Raport `/summary` obsługuje teraz dowolną liczbę uczestników (min. 2). Dane tytułów mają strukturę `by_user: {nick: {rate, date, comment, favorite}}` zamiast sztywnych `_a`/`_b`.",
    )

    embed.add_field(
        name="📊 Nowe wykresy i filtry (Chart.js)",
        value="Pasek filtru różnicy dat seansów (ten sam wieczór / tydzień / różne czasy). Wykres Wy vs Społeczność i Krytycy z półprzezroczystym tłem. Dynamiczne kolory uczestników z palety.",
    )

    embed.add_field(
        name="📅 Rozdziały historii i Świeżynki vs Wykopaliska",
        value="Automatyczny podział wspólnej historii seansów przy przerwach > 30 dni. Podział tytułów na 4 koszyki wiekowe (0–1 / 2–5 / 6–15 / 16+ lat).",
    )

    embed.add_field(
        name="💬 Komentarze, serduszka i rekomendacje",
        value="Komentarze wszystkich uczestników widoczne w tabeli. Wspólne i indywidualne serduszka. Sekcja 'Warte nadrobienia' per uczestnik (top 6 tytułów).",
    )

    embed.add_field(
        name="📐 Metryki w jednej linii",
        value="Kafelki i wiersze tabeli używają `flex-wrap: nowrap` — wartości nigdy nie łamią się na dwa wiersze.",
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


def load(bot: lightbulb.BotApp) -> None:
    bot.add_plugin(info_plugin)
