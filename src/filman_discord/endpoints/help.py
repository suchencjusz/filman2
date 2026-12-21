from datetime import datetime

import hikari
import lightbulb

from filman_discord.utils.version import BOT_VERSION

help_plugin = lightbulb.Plugin("Help")


@help_plugin.command
@lightbulb.command("help", "pomoc")
@lightbulb.implements(lightbulb.SlashCommandGroup)
async def help_group(_: lightbulb.SlashContext) -> None:
    pass


@help_group.child
@lightbulb.command("configure", "konfiguracja serwera")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def configure_subcommand(ctx: lightbulb.SlashContext) -> None:
    embed = hikari.Embed(title="`/configure`", colour=0xFFC200, timestamp=datetime.now().astimezone())

    embed.add_field(name="`/configure channel`", value="Ustawia kanał powiadomień")

    embed.set_footer(
        text=f"Filman {BOT_VERSION} · Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )

    await ctx.respond(embed)

@help_group.child
@lightbulb.command("tools", "narzędzia bota")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def tools_subcommand(ctx: lightbulb.SlashContext) -> None:
    embed = hikari.Embed(title="`/tools`", colour=0xFFC200, timestamp=datetime.now().astimezone())

    embed.add_field(
        name="`/tools extract_links_basic channel ignore_bot`",
        value="Ekstrahuje wszystkie linki filmweb/imdb/letterboxd z ostatnich 1000 wiadomości na kanale i zwraca je w pliku csv",
    )

    embed.add_field(
        name="`/tools extract_links_advanced channel ignore_bot`",
        value="Ekstrahuje wszystkie linki filmweb/imdb/letterboxd z ostatnich 1000 wiadomości na kanale, wraz z nazwami użytkowników, nazwami filmów i zwraca je w pliku csv",
    )

    embed.set_footer(
        text=f"Filman {BOT_VERSION} · Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )

    await ctx.respond(embed)

@help_group.child
@lightbulb.command("filmweb", "akcje związane z kontem filmweb")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def filmweb_subcommand(ctx: lightbulb.SlashContext) -> None:
    embed = hikari.Embed(title="`/filmweb`", colour=0xFFC200, timestamp=datetime.now().astimezone())

    embed.add_field(
        name="`/filmweb me filmweb_username`",
        value="Monitoruje konto filmweb",
    )

    embed.add_field(
        name="`/filmweb cancel`",
        value="Anuluje monitorowanie konta filmweb i usuwa dane z bazy danych",
    )

    embed.add_field(
        name="`/filmweb stop`",
        value="Anuluje wysyłanie powiadomień na danym serwerze",
    )

    embed.add_field(
        name="`/filmweb stop_everything`",
        value="Anuluje wysyłanie powiadomień na wszystkich serwerach - usuwa dane użytkownika z bazy danych",
    )

    embed.add_field(
        name="`/filmweb here`",
        value="Dopisuje użytkownika do listy powiadomień na danym serwerze",
    )

    embed.add_field(
        name="`/filmweb last10 [user] [typ]`",
        value="Ostatnio ocenione filmy/seriale",
    )

    embed.add_field(
        name="`/filmweb w2s user_1 [user_2..user_5] [common] [typ]`",
        value="Losuje tytuł z list „chcę zobaczyć” na żywo z Filmwebu; `common` losuje tylko z części wspólnej",
    )

    embed.add_field(
        name="`/filmweb pick [user_1..user_4] [min_osob] [typ] [gatunek] [max_czas_min]`",
        value=(
            "Losuje 3 filmy/seriale z lokalnej watchlisty ekipy (bez odpytywania Filmwebu). "
            "Wszystkie argumenty są opcjonalne — bez nich losuje z listy autora. "
            "`min_osob` pozwala dopuścić tytuły obecne np. u 3 z 4 osób, a `gatunek` "
            "przyjmuje kilka wartości po przecinku; menu pod wynikami filtruje gatunki na żywo."
        ),
    )

    embed.add_field(
        name="`/filmweb seans [user_1..user_4]`",
        value=(
            "Wybór filmu lub serialu z watchlist ekipy: dostajesz plik HTML z filtrami (czas, gatunki ✅/⛔ "
            "z kolejnością, ocena, rok, kraje) i losowaniem 🎲. Zaznacz ➕ kilka tytułów i zatwierdź, by losować "
            "tylko spośród nich. Działa lokalnie, bez odpytywania Filmwebu."
        ),
    )

    embed.add_field(
        name="`/filmweb summary user_1 [user_2..user_4]`",
        value="Generuje interaktywny raport HTML/PNG wspólnych seansów (KPI, wykresy, macierz par)",
    )

    embed.add_field(
        name="`/filmweb export user:@nick format:json/csv`",
        value="Eksportuje listę obejrzanych filmów/seriali użytkownika do pliku json/csv",
    )

    embed.set_footer(
        text=f"Filman {BOT_VERSION} · Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )

    await ctx.respond(embed)


@help_group.child
@lightbulb.command("info", "informacje o bocie")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def info_subcommand(ctx: lightbulb.SlashContext) -> None:
    embed = hikari.Embed(title="`/info`", colour=0xFFC200, timestamp=datetime.now().astimezone())

    embed.add_field(name="`/info basic`", value="Podstawowe informacje o bocie")
    embed.add_field(name="`/info database`", value="Informacje o bazie danych")
    embed.add_field(name="`/info tasks`", value="Statystyki i aktualne zadania bota")
    embed.add_field(name="`/info filmweb`", value="Ważność sesji (tokenu) Filmweb do pełnej historii ocen")

    embed.set_footer(
        text=f"Filman {BOT_VERSION} · Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )

    await ctx.respond(embed)


@help_group.child
@lightbulb.command("admin", "komendy administratora bota")
@lightbulb.implements(lightbulb.SlashSubCommand)
async def admin_subcommand(ctx: lightbulb.SlashContext) -> None:
    embed = hikari.Embed(title="`/admin`", colour=0xFFC200, timestamp=datetime.now().astimezone())

    embed.add_field(
        name="`/admin filmweb_cookies ciastka`",
        value="Ustawia sesję Filmweb potrzebną do pełnej historii ocen (tylko administrator bota)",
    )

    embed.set_footer(
        text=f"Filman {BOT_VERSION} · Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )

    await ctx.respond(embed)


def load(bot: lightbulb.BotApp) -> None:
    bot.add_plugin(help_plugin)
