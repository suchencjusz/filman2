import logging
from datetime import datetime

import asyncio
import io
import json
import csv
import random
import time
import uuid
import hikari
import lightbulb

from filman_discord.utils import watchlist_pick_logic
from filman_discord.utils.local_api import fetch_local_mappings as _fetch_local_mappings
from filman_discord.utils.filmweb_last10_logic import last10, last_n_media
from filman_discord.utils.filmweb_w2s_logic import MediaType, process_media
from filman_discord.utils.seans_command import run_seans
from filman_discord.utils.star_counter import star_emoji_counter

tracker_plugin = lightbulb.Plugin("Filmweb")

# The same option names, values and wording in every /filmweb subcommand.
TYPE_CHOICES = ["Wszystkie", "Filmy", "Seriale"]
TYPE_DESCRIPTION = "Filmy, seriale czy wszystko naraz (domyślnie: wszystko)"
FRIEND_DESCRIPTION = "Znajomy do seansu (opcjonalnie — Ty jesteś dodany automatycznie)"


@tracker_plugin.command
@lightbulb.command("filmweb", "interakcje z filmwebem")
@lightbulb.implements(lightbulb.SlashCommandGroup)
async def tracker_group(_: lightbulb.SlashContext) -> None:
    pass

#todo sprawdz czy dziala
#
# wniosek: niemozliwe do zrobienia bo jest jakis magiczny limit nowych lini w embedach albo cos xd bruh
#
# todo
#
# chyba jest jakis limit nowych lini czy cos
# @tracker_group.child
# @lightbulb.option(
#     "typ",
#     "film / serial",
#     type=str,
#     required=True,
#     choices=["film", "serial"],
#     default="film",
# )
# @lightbulb.option(
#     "amount",
#     "Ilość filmów/seriali do wyświetlenia",
#     type=int,
#     required=True,
#     default=5,
# )
# @lightbulb.option("user", "Użytkownik", type=hikari.User, required=False)
# @lightbulb.command("last_n", "ostatnie N ocenionych filmów/serialów", pass_options=True)
# @lightbulb.implements(lightbulb.SlashSubCommand)
# async def last_n_subcommand(
#     ctx: lightbulb.SlashContext,
#     typ: str,
#     user: hikari.User,
#     amount: int,
# ) -> None:
    
#     if user is None:
#         user = ctx.author

#     typ = "movies" if typ == "film" else "series"
#     last_n_parsed = ""

#     async with ctx.bot.d.client_session.get(
#         f"http://filman_server:8000/filmweb/user/watched/{typ}/get_all",
#         params={"discord_id": ctx.author.id},
#     ) as resp:
#         if not resp.ok:
#             await ctx.respond(
#                 f"API zwróciło {resp.status} status :c",
#                 flags=hikari.MessageFlag.EPHEMERAL,
#             )
#             return

#         media = await resp.json()

#         last_n_parsed = last_n_media(media, typ, amount)

#     if len(last_n_parsed) == 0:
#         embed = hikari.Embed(
#             title=f"Nie znaleziono żadnych ocenionych {typ}!", # todo napraw odmianę
#             colour=0xFF4400,
#             timestamp=datetime.now().astimezone(),
#         )
#         embed.set_footer(
#             text=f"Requested by {ctx.author}",
#             icon=ctx.author.display_avatar_url,
#         )
#         await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
#         return
    
#     base_suffix = "\n\n*Zbyt dużo wyników (limit 4096 znaków)*"
#     max_len = 4096

#     if len(last_n_parsed) > (max_len - len(base_suffix)):
#         original_len = len(last_n_parsed)

#         removed = 0
#         for _ in range(6):
#             info_suffix = f"{base_suffix} (skrócono o {removed} znaków)"
#             allowed = max_len - len(info_suffix) - 3
#             if allowed < 0:
#                 last_n_parsed = base_suffix
#                 break
#             new_removed = original_len - allowed
#             if new_removed == removed:
#                 last_n_parsed = last_n_parsed[:allowed].rstrip() + "..." + info_suffix
#                 break
#             removed = new_removed
#         else:
#             info_suffix = base_suffix
#             allowed = max_len - len(info_suffix) - 3
#             if allowed < 0:
#                 last_n_parsed = base_suffix
#             else:
#                 last_n_parsed = last_n_parsed[:allowed].rstrip() + "..." + info_suffix

#     logging.critical(f"Last N parsed: {last_n_parsed}")
#     logging.critical(f"size {len(last_n_parsed)}")

#     typ = "filmy" if typ == "movie" else "seriale"
#     embed = hikari.Embed(
#         title=f"Ostatnio ocenione {typ} ({amount}):",
#         description=last_n_parsed,
#         colour=0xFFC200,
#         timestamp=datetime.now().astimezone(),
#     )
#     embed.set_footer(
#         text=f"Requested by {ctx.author}",
#         icon=ctx.author.display_avatar_url,
#     )
    
#     await ctx.respond(embed)



@tracker_group.child
@lightbulb.option("typ", TYPE_DESCRIPTION, type=str, required=False, choices=TYPE_CHOICES, default="Wszystkie")
@lightbulb.option("user", "Użytkownik (domyślnie ty)", type=hikari.User, required=False)
@lightbulb.command("last10", "ostatnio ocenione filmy/seriale", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def last10_subcommand(
    ctx: lightbulb.SlashContext,
    typ: str,
    user: hikari.User,
) -> None:

    if user is None:
        user = ctx.author

    if user.is_bot:
        embed = hikari.Embed(
            title="Nie możesz sprawdzać ocen bota, zostaw go w spokoju!",
            colour=0xFF4400,
            timestamp=datetime.now().astimezone(),
        )
        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )
        return await ctx.respond(embed)

    media_type = {"Filmy": "film", "Seriale": "serial"}.get(typ)  # None = both
    last10_parsed = ""
    params = {"discord_id": user.id}
    if media_type:
        params["media_type"] = media_type

    async with ctx.bot.d.client_session.get(
        "http://filman_server:8000/filmweb/watched",
        params=params,
    ) as resp:
        if not resp.ok:
            await ctx.respond(
                f"API zwróciło {resp.status} status :c",
                flags=hikari.MessageFlag.EPHEMERAL,
            )
            return

        media = await resp.json()

        last10_parsed = last10(media, media_type or "film")

    if len(last10_parsed) == 0:
        typ_empty = {"film": "filmów", "serial": "seriali"}.get(media_type, "filmów ani seriali")
        embed = hikari.Embed(
            title=f"Nie znaleziono żadnych ocenionych {typ_empty}!",
            colour=0xFF4400,
            timestamp=datetime.now().astimezone(),
        )
        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )
        await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
        return

    typ = {"film": "filmy", "serial": "seriale"}.get(media_type, "filmy i seriale")

    embed = hikari.Embed(
        title=f"Ostatnio ocenione {typ} {user.username}:",
        description=last10_parsed,
        colour=0xFFC200,
        timestamp=datetime.now().astimezone(),
    )
    embed.set_footer(
        text=f"Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )

    await ctx.respond(embed)


#
#
#


@tracker_group.child
# @lightbulb.cooldown(1, 60, bucket=lightbulb.CooldownBucketType.user)
@lightbulb.option("filmweb_username", "nazwa użytkownika na filmwebie", required=True, type=str)
@lightbulb.command("me", "monitoruj swoje konto filmweb", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def me_subcommand(ctx: lightbulb.SlashContext, filmweb_username: str) -> None:
    async with ctx.bot.d.client_session.post(
        "http://filman_server:8000/users/create",
        json={"discord_id": ctx.author.id},
    ) as resp1:
        pass

    async with ctx.bot.d.client_session.get(
        "http://filman_server:8000/users/get",
        params={"discord_id": ctx.author.id},
    ) as resp2:
        if not resp2.ok:
            await ctx.respond(
                f"API zwróciło {resp2.status} status :c (2)",
                flags=hikari.MessageFlag.EPHEMERAL,
            )
            return
        else:
            resp2_json = await resp2.json()
            user_id = resp2_json.get("id")

    async with ctx.bot.d.client_session.post(
        "http://filman_server:8000/filmweb/user/mapping/set",
        json={"user_id": user_id, "filmweb_id": filmweb_username},
    ) as resp3:
        if not resp3.ok:
            if resp3.status == 404:
                embed = hikari.Embed(
                    title=f"Nie znaleziono użytkownika '{filmweb_username}' na filmwebie!",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )
                embed.set_footer(
                    text=f"Requested by {ctx.author}",
                    icon=ctx.author.display_avatar_url,
                )
                await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
            elif resp3.status == 409:
                embed = hikari.Embed(
                    title=f"Użytkownik '{filmweb_username}' jest już monitorowany!",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )
                embed.add_field(
                    name="Zmiana konta filmweb",
                    value="""Jeśli chcesz zmienić monitorowane konto filmweb, musisz najpierw usunąć obecne!
                    W tym celu użyj komendy `/filmweb cancel`""",
                    inline=True,
                )
                embed.set_footer(
                    text=f"Requested by {ctx.author}",
                    icon=ctx.author.display_avatar_url,
                )
                await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
            else:
                await ctx.respond(
                    f"API zwróciło {resp3.status} status :c",
                    flags=hikari.MessageFlag.EPHEMERAL,
                )
            return

    embed = hikari.Embed(
        title=f"Konto {filmweb_username} zostało dodane!",
        colour=0xFFC200,
        timestamp=datetime.now().astimezone(),
    )
    embed.add_field(
        name="Inicializacja",
        value="Inicjalizacja twoich danych może chwilę potrwać, więc nie martw się, jeśli nie dostaniesz od razu powiadomienia!",
        inline=True,
    )
    embed.add_field(
        name="Powiadomienia na tym serwerze",
        value="Aby włączyć powiadomienia na tym serwerze, użyj komendy `/filmweb here`",
        inline=True,
    )
    embed.set_footer(
        text=f"Requested by {ctx.author}",
        icon=ctx.author.display_avatar_url,
    )
    await ctx.respond(embed)

    # scrap user watched data
    async with ctx.bot.d.client_session.get(f"http://filman_server:8000/tasks/new/scrap/filmweb/users/movies") as resp:
        pass

    async with ctx.bot.d.client_session.get(f"http://filman_server:8000/tasks/new/scrap/filmweb/users/series") as resp:
        pass

    return


@tracker_group.child
@lightbulb.command("here", "powiadamiaj na tym serwerze", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def here_subcommand(ctx: lightbulb.SlashContext) -> None:

    async with ctx.bot.d.client_session.get(
        f"http://filman_server:8000/users/add_to_guild?discord_id={ctx.author.id}&discord_guild_id={ctx.guild_id}"
    ) as resp:
        if not resp.ok:
            if resp.status == 404:
                embed = hikari.Embed(
                    title=f"Twoje konto nie jest monitorowane! Użyj `/filmweb me`",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )

                embed.set_footer(
                    text=f"Requested by {ctx.author}",
                    icon=ctx.author.display_avatar_url,
                )

                await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
                return

            if resp.status == 405:
                embed = hikari.Embed(
                    title=f"Nie znaleziono serwera w bazie danych! Użyj `/configure channel`, aby go dodać!",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )

                embed.set_footer(
                    text=f"Requested by {ctx.author}",
                    icon=ctx.author.display_avatar_url,
                )

                await ctx.respond(embed)
                return

            if resp.status == 409:
                embed = hikari.Embed(
                    title=f"Już monitorujesz ten serwer!",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )

                embed.set_footer(
                    text=f"Requested by {ctx.author}",
                    icon=ctx.author.display_avatar_url,
                )

                await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
                return

            await ctx.respond(
                f"API zwróciło {resp.status} status :c",
                flags=hikari.MessageFlag.EPHEMERAL,
            )
            return

        embed = hikari.Embed(
            title=f"Powiadomienia zostały skonfigurowane!",
            colour=0xFFC200,
            timestamp=datetime.now().astimezone(),
        )

        embed.add_field(
            name="Użytkownik",
            value=ctx.author.mention,
            inline=True,
        )

        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )

        await ctx.respond(embed)


@tracker_group.child
@lightbulb.command("stop", "przestań powiadamiać na tym serwerze", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def stop_subcommand(ctx: lightbulb.SlashContext) -> None:
    async with ctx.bot.d.client_session.delete(
        f"http://filman_server:8000/users/remove_from_guild?discord_user_id={ctx.author.id}&discord_guild_id={ctx.guild_id}"
    ) as resp:
        if not resp.ok:
            if resp.status == 404:
                embed = hikari.Embed(
                    title=f"Nie monitorujesz tego serwera!",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )

                embed.set_footer(
                    text=f"Requested by {ctx.author}",
                    icon=ctx.author.display_avatar_url,
                )

                await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
                return

            await ctx.respond(
                f"API zwróciło {resp.status} status :c",
                flags=hikari.MessageFlag.EPHEMERAL,
            )
            return

        embed = hikari.Embed(
            title=f"Przestałeś monitorować ten serwer!",
            colour=0xFFC200,
            timestamp=datetime.now().astimezone(),
        )

        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )

        await ctx.respond(embed)


@tracker_group.child
@lightbulb.command("stop_everything", "przestań powiadamiać na WSZYSTKICH serwerach", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def stop_everything_subcommand(ctx: lightbulb.SlashContext) -> None:
    async with ctx.bot.d.client_session.delete(
        f"http://filman_server:8000/users/remove_from_all_guilds?discord_user_id={ctx.author.id}"
    ) as resp:
        if not resp.ok:
            if resp.status == 404:
                embed = hikari.Embed(
                    title=f"Nie monitorujesz żadnego serwera!",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )

                embed.set_footer(
                    text=f"Requested by {ctx.author}",
                    icon=ctx.author.display_avatar_url,
                )

                await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
                return

            await ctx.respond(
                f"API zwróciło {resp.status} status :c",
                flags=hikari.MessageFlag.EPHEMERAL,
            )
            return

        embed = hikari.Embed(
            title=f"Przestałeś monitorować WSZYSTKIE serwery!",
            colour=0xFFC200,
            timestamp=datetime.now().astimezone(),
        )

        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )

        await ctx.respond(embed)


# @tracker_group.child
# @lightbulb.command("list", "lista powiadomień", pass_options=True)


@tracker_group.child
@lightbulb.command("cancel", "przestań monitorować konto filmweb", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def cancel_subcommand(ctx: lightbulb.SlashContext) -> None:
    async with ctx.bot.d.client_session.delete(
        "http://filman_server:8000/filmweb/user/mapping/delete",
        params={"discord_id": ctx.author.id},
    ) as resp:
        if resp.status == 404:
            embed = hikari.Embed(
                title=f"Nie monitorujesz żadnego konta filmweb!",
                colour=0xFF4400,
                timestamp=datetime.now().astimezone(),
            )
            embed.set_footer(
                text=f"Requested by {ctx.author}",
                icon=ctx.author.display_avatar_url,
            )
            await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
            return

        if not resp.ok:
            embed = hikari.Embed(
                title=f"API zwróciło {resp.status} status :c",
                colour=0xFF4400,
                timestamp=datetime.now().astimezone(),
            )
            embed.set_footer(
                text=f"Requested by {ctx.author}",
                icon=ctx.author.display_avatar_url,
            )
            await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
            return

        embed = hikari.Embed(
            title=f"To koniec monitorowania twojego konta filmweb!",
            colour=0xFFC200,
            timestamp=datetime.now().astimezone(),
        )

        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )

        await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)
        return


# todo: draw within common friends list
@tracker_group.child
@lightbulb.option("typ", TYPE_DESCRIPTION, type=str, required=False, choices=TYPE_CHOICES, default="Wszystkie")
@lightbulb.option(
    "common",
    "Losuj tylko z części wspólnej list",
    type=bool,
    required=False,
    autocomplete=False,
)
@lightbulb.option("user_5", "Osoba 5", type=hikari.User, required=False)
@lightbulb.option("user_4", "Osoba 4", type=hikari.User, required=False)
@lightbulb.option("user_3", "Osoba 3", type=hikari.User, required=False)
@lightbulb.option("user_2", "Osoba 2", type=hikari.User, required=False)
@lightbulb.option("user_1", "Osoba 1", type=hikari.User, required=True)
@lightbulb.command(
    "w2s",
    "wylosuj tytuł z listy „chcę zobaczyć” (na żywo z Filmwebu)",
    pass_options=True,
)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def w2s_subcommand(
    ctx: lightbulb.SlashContext,
    user_1: hikari.User,
    user_2: hikari.User = None,
    user_3: hikari.User = None,
    user_4: hikari.User = None,
    user_5: hikari.User = None,
    common: bool = False,
    typ: str = "Wszystkie",
) -> None:
    users = [user_1, user_2, user_3, user_4, user_5]
    mentioned_users = [user.mention for user in users if user is not None]

    for user in users:
        if user is not None:
            if user.is_bot:
                embed = hikari.Embed(
                    title="Nie możesz losować filmów dla bota, zostaw go w spokoju!",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )
                embed.set_footer(
                    text=f"Requested by {ctx.author}",
                    icon=ctx.author.display_avatar_url,
                )
                return await ctx.respond(embed)

    if len(mentioned_users) == 0:
        embed = hikari.Embed(
            title="Nie podano użytkowników!",
            colour=0xFF4400,
            timestamp=datetime.now().astimezone(),
        )
        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )
        return await ctx.respond(embed)

    if len(mentioned_users) == 1 and common is True:
        embed = hikari.Embed(
            title="Nie możesz losować wspólnych filmów dla jednej osoby, przecież to nie ma sensu xd",
            colour=0xFF4400,
            timestamp=datetime.now().astimezone(),
        )
        embed.set_footer(
            text=f"Requested by {ctx.author}",
            icon=ctx.author.display_avatar_url,
        )
        return await ctx.respond(embed)

    response = f"Oznaczono {len(mentioned_users)} użytkowników:\n" + "\n".join(mentioned_users)

    embed = hikari.Embed(
        title=f"Losowanie `{typ}`...",
        description=response,
        colour=0xFFC200,
        timestamp=datetime.now().astimezone(),
    )

    await ctx.respond(embed)

    logging.debug(f"Processing users: {users}")

    media_types = {"Filmy": [MediaType.FILM], "Seriale": [MediaType.SERIAL]}.get(typ, list(MediaType))

    await ctx.edit_last_response(content=await process_media(users, common, media_types=media_types), embed=None)

@tracker_group.child
@lightbulb.option(
    "format",
    "Format eksportu",
    type=str,
    required=False,
    choices=["json", "csv"],
    default="json",
)
@lightbulb.option("user", "Użytkownik (domyślnie ty)", type=hikari.User, required=False)
@lightbulb.command("export", "eksportuj ocenione filmy i seriale do pliku", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def export_subcommand(
    ctx: lightbulb.SlashContext,
    format: str,
    user: hikari.User,
) -> None:
    if user is None:
        user = ctx.author

    if user.is_bot:
        embed = hikari.Embed(
            title="Nie możesz eksportować danych bota!",
            colour=0xFF4400,
            timestamp=datetime.now().astimezone(),
        )
        embed.set_footer(text=f"Requested by {ctx.author}", icon=ctx.author.display_avatar_url)
        return await ctx.respond(embed, flags=hikari.MessageFlag.EPHEMERAL)

    await ctx.respond("Przygotowuję eksport danych...", flags=hikari.MessageFlag.EPHEMERAL)

    async with ctx.bot.d.client_session.get(
        "http://filman_server:8000/filmweb/user/watched/export",
        params={"discord_id": user.id},
    ) as resp:
        if not resp.ok:
            if resp.status == 404:
                embed = hikari.Embed(
                    title="Nie znaleziono żadnych ocenionych filmów/seriali!",
                    colour=0xFF4400,
                    timestamp=datetime.now().astimezone(),
                )
                embed.set_footer(text=f"Requested by {ctx.author}", icon=ctx.author.display_avatar_url)
                return await ctx.edit_last_response(content=None, embed=embed)

            return await ctx.edit_last_response(content=f"API zwróciło {resp.status} status :c")

        data = await resp.json()

    if format == "json":
        json_str = json.dumps(data, indent=2, ensure_ascii=False)
        file_bytes = io.BytesIO(json_str.encode("utf-8"))
        filename = f"filman_export_{user.id}.json"
    else:
        csv_buffer = io.StringIO()
        csv_writer = csv.writer(csv_buffer, delimiter=";")
        csv_writer.writerow([
            "typ", "id", "tytuł", "rok", "rok_końca", "ocena_użytkownika", 
            "komentarz", "ulubiony", "data_obejrzenia", "ocena_społeczności", "ocena_krytyków"
        ])

        for movie in data.get("movies", []):
            csv_writer.writerow([
                "film",
                movie["id"],
                movie["title"],
                movie["year"],
                "",
                movie["user_rate"],
                movie["user_comment"] or "",
                movie["favorite"],
                movie["date_watched"],
                movie["community_rate"],
                movie["critics_rate"],
            ])

        for series in data.get("series", []):
            csv_writer.writerow([
                "serial",
                series["id"],
                series["title"],
                series["year"],
                series["other_year"] or "",
                series["user_rate"],
                series["user_comment"] or "",
                series["favorite"],
                series["date_watched"],
                series["community_rate"],
                series["critics_rate"],
            ])

        csv_buffer.seek(0)
        file_bytes = io.BytesIO(csv_buffer.getvalue().encode("utf-8"))
        filename = f"filman_export_{user.id}.csv"

    embed = hikari.Embed(
        title="Eksport zakończony!",
        description=f"Wyeksportowano **{data['total_movies']}** filmów i **{data['total_series']}** seriali dla {user.mention}",
        colour=0xFFC200,
        timestamp=datetime.now().astimezone(),
    )
    embed.set_footer(text=f"Requested by {ctx.author}", icon=ctx.author.display_avatar_url)

    await ctx.edit_last_response(
        content=None,
        embed=embed,
        attachment=hikari.Bytes(file_bytes, filename),
    )


@tracker_group.child
@lightbulb.option("date_to", "Do YYYY-MM-DD", type=str, required=False, default=None)
@lightbulb.option("date_from", "Od YYYY-MM-DD", type=str, required=False, default=None)
@lightbulb.option(
    "period",
    "Zakres",
    type=str,
    required=False,
    choices=["all", "last_year"],
    default="all",
)
@lightbulb.option("user_4", "Osoba 4", type=hikari.User, required=False)
@lightbulb.option("user_3", "Osoba 3", type=hikari.User, required=False)
@lightbulb.option("user_2", "Osoba 2", type=hikari.User, required=False)
@lightbulb.option("user_1", "Osoba 1", type=hikari.User, required=True)
@lightbulb.command("summary", "raport ekipy (PNG + HTML)", pass_options=True)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def summary_subcommand(
    ctx: lightbulb.SlashContext,
    user_1: hikari.User,
    user_2: hikari.User | None = None,
    user_3: hikari.User | None = None,
    user_4: hikari.User | None = None,
    period: str = "all",
    date_from: str | None = None,
    date_to: str | None = None,
) -> None:
    from pathlib import Path
    import tempfile
    from filman_reports.summary_export import export_summary
    from filman_reports.summary_service import compute_summary, group_from_exports

    async def _fetch_mapping(discord_id: int) -> str | None:
        async with ctx.bot.d.client_session.get(
            "http://filman_server:8000/filmweb/user/mapping/get",
            params={"discord_id": discord_id},
        ) as resp:
            if not resp.ok:
                return None
            data = await resp.json()
            return data.get("filmweb_id")

    async def _fetch_export(discord_id: int) -> tuple[int, dict | None]:
        async with ctx.bot.d.client_session.get(
            "http://filman_server:8000/filmweb/user/watched/export",
            params={"discord_id": discord_id},
        ) as resp:
            if not resp.ok:
                return resp.status, None
            return resp.status, await resp.json()

    selected_users = [user for user in (user_1, user_2, user_3, user_4) if user is not None]
    for user in selected_users:
        if user.is_bot:
            return await ctx.respond(
                "Nie można porównać z botem.",
                flags=hikari.MessageFlag.EPHEMERAL,
            )
        if user.id == ctx.author.id:
            return await ctx.respond(
                "Nie możesz wybrać samego siebie — jesteś już automatycznie uwzględniony w raporcie.",
                flags=hikari.MessageFlag.EPHEMERAL,
            )

    author_login = await _fetch_mapping(ctx.author.id)
    participants: list[dict] = [
        {"user": ctx.author, "login": author_login},
    ]
    seen_ids = {ctx.author.id}
    seen_logins = {author_login.lower()} if author_login else set()

    for user in selected_users:
        if user.id in seen_ids:
            continue
        login = await _fetch_mapping(user.id)
        normalized_login = login.lower() if login else None
        if normalized_login and normalized_login in seen_logins:
            if login and author_login and normalized_login == author_login.lower():
                return await ctx.respond(
                    "Nie możesz wybrać samego siebie — jesteś już automatycznie uwzględniony w raporcie.",
                    flags=hikari.MessageFlag.EPHEMERAL,
                )
            continue
        seen_ids.add(user.id)
        if normalized_login:
            seen_logins.add(normalized_login)
        participants.append({"user": user, "login": login})

    if len(participants) < 2:
        return await ctx.respond(
            "Wybierz co najmniej jedną inną osobę do raportu.",
            flags=hikari.MessageFlag.EPHEMERAL,
        )

    await ctx.respond("Generuję raport ekipy...")

    exports: dict[str, dict] = {}
    failures: list[str] = []
    for participant in participants:
        user = participant["user"]
        status, data = await _fetch_export(user.id)
        if data is None:
            failures.append(f"{user.username}: HTTP {status}")
            continue
        label = user.username
        if label in exports:
            label = f"{user.username} ({user.id})"
        exports[label] = data

    if len(exports) < 2:
        return await ctx.edit_last_response(
            content="Nie udało się pobrać danych uczestników. " + ", ".join(failures)
        )

    pairs = group_from_exports(exports)
    summary = await asyncio.to_thread(
        compute_summary,
        pairs,
        participants=list(exports.keys()),
        period=period,
        date_from=date_from,
        date_to=date_to,
    )

    with tempfile.TemporaryDirectory() as tmp:
        # Poster downloads from fwcdn.pl and Pillow rendering are blocking, so keep
        # them off the Discord event loop.
        html_path, png_path = await asyncio.to_thread(export_summary, summary, out_dir=Path(tmp))
        png_bytes = io.BytesIO(png_path.read_bytes())
        html_bytes = io.BytesIO(html_path.read_bytes())
        png_name = png_path.name
        html_name = html_path.name

    basics = summary["basics"]
    ratings = summary["ratings"]
    cinema = summary.get("cinema", {})
    people = summary.get("people", {}).get("group", {})
    genres = summary.get("genres", {}).get("most_watched", [])
    watchlist = summary.get("watchlist", {})
    range_txt = f"{date_from or 'początek'} → {date_to or 'dziś'}" if (date_from or date_to) else period
    minutes = basics.get("total_duration_minutes")
    screen_time = (
        f"{minutes / 60:.1f} h ({minutes / 1440:.1f} dni)" if minutes else "brak danych o czasie"
    )
    top_genre = genres[0]["name"] if genres else "—"
    top_actors = people.get("actors", {}).get("most_watched", [])
    top_actor = top_actors[0]["name"] if top_actors else "—"

    participant_names = list(exports.keys())
    title_names = " × ".join(participant_names)
    if len(title_names) > 220:
        title_names = title_names[:217] + "..."
    failure_note = f"\nPominięci: {', '.join(failures)}" if failures else ""
    embed = hikari.Embed(
        title=f"Podsumowanie: {title_names}",
        description=(
            f"Zakres: **{range_txt}**\n"
            f"Uczestnicy: **{len(participant_names)}**\n"
            f"Wspólne tytuły: **{basics['total_count']}** ({basics['movies_count']} filmów, {basics['series_count']} seriali)\n"
            f"Zgodność gustu: **{ratings['agreement_pct']:.1f}%**\n"
            f"Czas filmów: **{screen_time}** · Wspólne wyjścia do kina: **{cinema.get('shared_outing_count', 0)}**\n"
            f"Top gatunek: **{top_genre}** · Top aktor: **{top_actor}**\n"
            f"Wspólna watchlista: **{watchlist.get('shared_count', 0)}** tytułów"
            f"{failure_note}"
        ),
        colour=0x38BDF8,
        timestamp=datetime.now().astimezone(),
    )
    profiles = summary.get("profiles") or {}
    solo_lines = []
    for name in participant_names:
        profile = profiles.get(name)
        if not profile:
            continue
        mean_all = profile.get("mean_all")
        mean_txt = f" · śr. {mean_all:.2f}" if mean_all is not None else ""
        solo_lines.append(
            f"**{name}**: {profile.get('total_count', 0)} tytułów "
            f"({profile.get('movies_count', 0)} filmów, {profile.get('series_count', 0)} seriali){mean_txt}"
        )
    if solo_lines:
        embed.add_field(
            name="Seanse ogółem (nie tylko wspólne)",
            value="\n".join(solo_lines)[:1024],
            inline=False,
        )
    embed.add_field(
        name="Interaktywny raport HTML",
        value=(
            "W pobranym pliku HTML klikaj pigułki uczestników u góry, aby porównywać "
            "dowolne pary lub całą ekipę — wszystkie KPI i wykresy przeliczą się na żywo."
        ),
        inline=False,
    )
    embed.set_footer(text=f"Requested by {ctx.author}", icon=ctx.author.display_avatar_url)

    await ctx.edit_last_response(
        content=None,
        embed=embed,
        attachments=[
            hikari.Bytes(png_bytes, png_name),
            hikari.Bytes(html_bytes, html_name),
        ],
    )


# Local ``/filmweb pick`` sessions.  Everything is resolved against the local
# database API; Filmweb itself is never queried by this command.
_WATCHLIST_PICK_SESSIONS: dict[str, dict] = {}
_WATCHLIST_PICK_TTL_SECONDS = 3600


def _cleanup_pick_sessions() -> None:
    now = time.time()
    for session_id, session in list(_WATCHLIST_PICK_SESSIONS.items()):
        if now - session.get("created_at", 0) > _WATCHLIST_PICK_TTL_SECONDS:
            _WATCHLIST_PICK_SESSIONS.pop(session_id, None)


def _truncate(value: object, limit: int) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def _fetch_local_genres(client_session) -> list[str]:
    if client_session is None:
        return list(watchlist_pick_logic.COMMON_GENRES)
    try:
        async with client_session.get("http://filman_server:8000/filmweb/genres") as resp:
            if not resp.ok:
                return list(watchlist_pick_logic.COMMON_GENRES)
            data = await resp.json()
            return [str(value) for value in data] if isinstance(data, list) else []
    except Exception:
        return list(watchlist_pick_logic.COMMON_GENRES)


async def _fetch_participant_local(client_session, mapping: dict):
    """Load one participant's watchlist from the local server API."""
    login = str(mapping.get("filmweb_id") or "")
    discord_id = mapping.get("discord_id")
    params: dict[str, object] = {"discord_id": discord_id} if discord_id else {"filmweb_id": login}
    async with client_session.get(
        "http://filman_server:8000/filmweb/user/watched/export", params=params
    ) as resp:
        if resp.ok:
            payload = await resp.json()
            return watchlist_pick_logic.watchlist_from_export(
                payload,
                login=login,
                discord_id=discord_id,
            )
        if resp.status != 404:
            raise watchlist_pick_logic.WatchlistPickError(
                f"Nie udało się pobrać watchlisty {login} (HTTP {resp.status})."
            )

    # A user without watched titles still may have a watchlist worth drawing from.
    async with client_session.get(f"http://filman_server:8000/filmweb/watchlist/{login}") as resp:
        if resp.ok:
            rows = await resp.json()
            return watchlist_pick_logic.watchlist_from_watchlist_rows(
                rows if isinstance(rows, list) else [],
                login=login,
                discord_id=discord_id,
            )
        if resp.status == 404:
            return watchlist_pick_logic.ParticipantWatchlist(
                login=login,
                discord_id=discord_id,
            )
        raise watchlist_pick_logic.WatchlistPickError(
            f"Nie udało się pobrać watchlisty {login} (HTTP {resp.status})."
        )


def _format_duration(minutes: int | None) -> str:
    if not minutes:
        return ""
    hours, mins = divmod(int(minutes), 60)
    if hours and mins:
        return f"{hours} h {mins} min"
    return f"{hours} h" if hours else f"{mins} min"


def _pick_header_embed(session: dict) -> hikari.Embed:
    participants = session.get("participants") or []
    labels = " · ".join(str(participant.get("login", "?")) for participant in participants)
    filters = []
    if session.get("typ") and str(session["typ"]).casefold() not in {"wszystkie", "wszystko", "all"}:
        filters.append(str(session["typ"]))
    genres = session.get("genres") or ([session["gatunek"]] if session.get("gatunek") else [])
    if genres:
        filters.append(f"gatunki: {', '.join(genres)}")
    if session.get("max_czas_min"):
        filters.append(f"do {session['max_czas_min']} min")
    filters.append(f"min. osób: {session.get('required', len(participants))}/{len(participants)}")
    embed = hikari.Embed(
        title="🎬 Watchlist pick",
        description=(
            f"**Ekipa:** {labels}\n"
            f"**Filtry:** {' · '.join(filters) or 'brak'}\n"
            f"*Dane wyłącznie z lokalnej bazy — bez odpytywania Filmwebu.*"
        ),
        colour=0xFFC200,
        timestamp=datetime.now().astimezone(),
    )
    if not (session.get("picks") or []):
        embed.add_field(
            name="Brak kandydatów",
            value="Dodaj tytuły do watchlisty, poluzuj `min_osob` lub usuń część filtrów.",
            inline=False,
        )
    embed.set_footer(text=f"Requested by {session.get('author_name', 'autor')}")
    return embed


def _pick_movie_embed(pick, index: int) -> hikari.Embed:
    meta = ["Serial" if pick.media_type == "series" else "Film"]
    if pick.year:
        meta.append(str(pick.year))
    duration = _format_duration(pick.duration_minutes)
    if duration:
        meta.append(duration)
    if pick.genres:
        meta.append(", ".join(pick.genres[:4]))
    holders = " · ".join(
        f"{login} {('★' * priority) if priority else '—'}" for login, priority in pick.users
    )
    embed = hikari.Embed(
        title=_truncate(pick.title, 240),
        url=pick.url,
        description=_truncate(pick.synopsis, 195) if pick.synopsis else hikari.UNDEFINED,
        colour=0xFFC200,
        timestamp=datetime.now().astimezone(),
    )
    embed.add_field(name="Metadane", value=" · ".join(meta), inline=False)
    embed.add_field(
        name="Pokrycie",
        value=f"👥 **{pick.coverage_text}** · priorytet śr. **{pick.priority_avg:.2f}**\nMa: {holders}"[:1024],
        inline=False,
    )
    if pick.poster_url:
        embed.set_thumbnail(pick.poster_url)
    embed.set_footer(text=f"Propozycja {index + 1}/3")
    return embed


def _pick_embeds(session: dict) -> list[hikari.Embed]:
    picks = session.get("picks") or []
    embeds = [_pick_header_embed(session)]
    for index, pick in enumerate(picks[:3]):
        embeds.append(_pick_movie_embed(pick, index))
    return embeds


def _pick_components(rest, session_id: str, session: dict) -> list:
    selected_genres = {str(genre).casefold() for genre in (session.get("genres") or [])}
    options = list(session.get("genre_options") or watchlist_pick_logic.COMMON_GENRES)[:25]
    select_row = rest.build_message_action_row()
    menu = hikari.impl.TextSelectMenuBuilder(
        custom_id=f"wlpick:genres:{session_id}",
        placeholder="Filtruj gatunki (0–5)",
        min_values=0,
        max_values=min(5, max(1, len(options))),
    )
    for genre in options:
        menu.add_option(
            str(genre)[:100],
            str(genre)[:100],
            is_default=str(genre).casefold() in selected_genres,
        )
    select_row.add_component(menu)
    button_row = rest.build_message_action_row()
    button_row.add_interactive_button(
        hikari.ButtonStyle.PRIMARY,
        f"wlpick:reroll:{session_id}",
        label="🎲 Losuj inne 3",
    )
    return [select_row, button_row]


def _build_pick_view(rest, session_id: str, session: dict):
    return _pick_embeds(session), _pick_components(rest, session_id, session)


@tracker_group.child
@lightbulb.option(
    "max_czas_min",
    "Maksymalny czas trwania w minutach, np. 120 (opcjonalnie)",
    type=int,
    required=False,
    min_value=15,
    max_value=600,
)
@lightbulb.option(
    "gatunek",
    "Gatunki po przecinku, np. Dramat, Sci-Fi (opcjonalnie)",
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.option("typ", TYPE_DESCRIPTION, type=str, required=False, choices=TYPE_CHOICES, default="Wszystkie")
@lightbulb.option(
    "min_osob",
    "U ilu osób tytuł musi być na liście (np. 3 z 4). Puste = u wszystkich",
    type=int,
    required=False,
    min_value=1,
    max_value=5,
)
@lightbulb.option(
    "user_4",
    FRIEND_DESCRIPTION,
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.option(
    "user_3",
    FRIEND_DESCRIPTION,
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.option(
    "user_2",
    FRIEND_DESCRIPTION,
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.option(
    "user_1",
    FRIEND_DESCRIPTION,
    type=str,
    required=False,
    autocomplete=True,
)
@lightbulb.command(
    "pick",
    "wylosuj film lub serial z lokalnej watchlisty ekipy",
    pass_options=True,
)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def pick_subcommand(
    ctx: lightbulb.SlashContext,
    user_1: str | None = None,
    user_2: str | None = None,
    user_3: str | None = None,
    user_4: str | None = None,
    min_osob: int | None = None,
    typ: str | None = None,
    gatunek: str | None = None,
    max_czas_min: int | None = None,
) -> None:
    """Draw shared watchlist propositions from the local database only."""
    _cleanup_pick_sessions()
    client_session = getattr(getattr(ctx.bot, "d", None), "client_session", None)
    try:
        mappings = await _fetch_local_mappings(client_session)
        participants = watchlist_pick_logic.resolve_participants(
            ctx.author.id,
            [user_1, user_2, user_3, user_4],
            mappings,
        )
    except watchlist_pick_logic.WatchlistPickError as exc:
        await ctx.respond(str(exc), flags=hikari.MessageFlag.EPHEMERAL)
        return

    participant_watchlists = []
    try:
        for mapping in participants:
            participant_watchlists.append(await _fetch_participant_local(client_session, mapping))
    except watchlist_pick_logic.WatchlistPickError as exc:
        await ctx.respond(str(exc), flags=hikari.MessageFlag.EPHEMERAL)
        return

    required = watchlist_pick_logic.required_coverage(min_osob, len(participants))
    selected_genres = list(watchlist_pick_logic.parse_genre_filter(gatunek))
    genre_options = await _fetch_local_genres(client_session)
    session_data = {
        "author_id": ctx.author.id,
        "author_name": getattr(ctx.author, "username", str(ctx.author.id)),
        "participants": [
            {"login": mapping.get("filmweb_id"), "discord_id": mapping.get("discord_id")}
            for mapping in participants
        ],
        "participant_watchlists": participant_watchlists,
        "min_osob": min_osob,
        "typ": typ,
        "gatunek": gatunek,
        "genres": selected_genres,
        "genre_options": genre_options or list(watchlist_pick_logic.COMMON_GENRES),
        "max_czas_min": max_czas_min,
        "required": required,
        "votes": {},
        "created_at": time.time(),
    }
    picks = watchlist_pick_logic.pick_candidates(
        participant_watchlists,
        min_osob=min_osob,
        typ=typ,
        gatunek=gatunek,
        max_czas_min=max_czas_min,
        limit=3,
    )
    session_data["picks"] = picks
    session_id = uuid.uuid4().hex
    _WATCHLIST_PICK_SESSIONS[session_id] = session_data
    embeds, components = _build_pick_view(ctx.bot.rest, session_id, session_data)
    await ctx.respond(embeds=embeds, components=components)


def _interaction_client_session(interaction):
    app = getattr(interaction, "app", None)
    app_data = getattr(app, "d", None)
    return getattr(app_data, "client_session", None)


@pick_subcommand.autocomplete("user_1", "user_2", "user_3", "user_4")
async def _pick_user_autocomplete(option, interaction):
    try:
        mappings = await _fetch_local_mappings(_interaction_client_session(interaction))
    except Exception:
        return []
    choices = watchlist_pick_logic.build_user_autocomplete(mappings, str(option.value or ""))
    return [
        hikari.impl.AutocompleteChoiceBuilder(name=choice["name"], value=choice["value"])
        for choice in choices
    ]


@pick_subcommand.autocomplete("gatunek")
async def _pick_genre_autocomplete(option, interaction):
    genres = await _fetch_local_genres(_interaction_client_session(interaction))
    choices = watchlist_pick_logic.build_genre_autocomplete(genres, str(option.value or ""))
    return [
        hikari.impl.AutocompleteChoiceBuilder(name=choice["name"], value=choice["value"])
        for choice in choices
    ]


@tracker_group.child
@lightbulb.option("user_4", FRIEND_DESCRIPTION, type=str, required=False, autocomplete=True)
@lightbulb.option("user_3", FRIEND_DESCRIPTION, type=str, required=False, autocomplete=True)
@lightbulb.option("user_2", FRIEND_DESCRIPTION, type=str, required=False, autocomplete=True)
@lightbulb.option("user_1", FRIEND_DESCRIPTION, type=str, required=False, autocomplete=True)
@lightbulb.command(
    "seans",
    "wybierz tytuł z watchlist ekipy (plik HTML z filtrami i losowaniem)",
    pass_options=True,
)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def seans_subcommand(
    ctx: lightbulb.SlashContext,
    user_1: str | None = None,
    user_2: str | None = None,
    user_3: str | None = None,
    user_4: str | None = None,
) -> None:
    await run_seans(ctx, [user_1, user_2, user_3, user_4])


seans_subcommand.autocomplete("user_1", "user_2", "user_3", "user_4")(_pick_user_autocomplete)


async def _respond_component_error(interaction, message: str) -> None:
    await interaction.create_initial_response(
        hikari.ResponseType.MESSAGE_CREATE,
        content=message,
        flags=hikari.MessageFlag.EPHEMERAL,
    )


async def _update_pick_message(interaction, session_id: str, session: dict) -> None:
    embeds, components = _build_pick_view(interaction.app.rest, session_id, session)
    await interaction.create_initial_response(
        hikari.ResponseType.MESSAGE_UPDATE,
        embeds=embeds,
        components=components,
    )


async def _handle_watchlist_pick_component(event: hikari.InteractionCreateEvent) -> None:
    interaction = event.interaction
    if not isinstance(interaction, hikari.ComponentInteraction):
        return
    parts = str(interaction.custom_id or "").split(":")
    if len(parts) < 3 or parts[0] != "wlpick":
        return

    _cleanup_pick_sessions()
    kind, session_id = parts[1], parts[2]
    session = _WATCHLIST_PICK_SESSIONS.get(session_id)
    if session is None:
        await _respond_component_error(interaction, "Ta sesja losowania wygasła — uruchom `/filmweb pick` ponownie.")
        return

    if kind == "genres":
        session["genres"] = [str(value) for value in (interaction.values or [])]
        session["gatunek"] = ", ".join(session["genres"])
        picks = watchlist_pick_logic.pick_candidates(
            session.get("participant_watchlists") or [],
            min_osob=session.get("min_osob"),
            typ=session.get("typ"),
            gatunek=session.get("gatunek"),
            max_czas_min=session.get("max_czas_min"),
            limit=3,
            rng=random.Random(),
        )
        session["picks"] = picks
        await _update_pick_message(interaction, session_id, session)
        return

    if kind == "reroll":
        if interaction.user.id != session.get("author_id"):
            await _respond_component_error(interaction, "Tylko autor komendy może wylosować inne propozycje.")
            return
        current_ids = [pick.id for pick in session.get("picks") or []]
        genre_filter = ", ".join(session.get("genres") or []) or session.get("gatunek")
        picks = watchlist_pick_logic.pick_candidates(
            session.get("participant_watchlists") or [],
            min_osob=session.get("min_osob"),
            typ=session.get("typ"),
            gatunek=genre_filter,
            max_czas_min=session.get("max_czas_min"),
            limit=3,
            rng=random.Random(),
            exclude_ids=current_ids,
        )
        if not picks:
            picks = watchlist_pick_logic.pick_candidates(
                session.get("participant_watchlists") or [],
                min_osob=session.get("min_osob"),
                typ=session.get("typ"),
                gatunek=genre_filter,
                max_czas_min=session.get("max_czas_min"),
                limit=3,
                rng=random.Random(),
            )
        session["picks"] = picks
        session["votes"] = {}
        await _update_pick_message(interaction, session_id, session)


def load(bot: lightbulb.BotApp) -> None:
    bot.add_plugin(tracker_plugin)
    bot.subscribe(hikari.InteractionCreateEvent, _handle_watchlist_pick_component)
