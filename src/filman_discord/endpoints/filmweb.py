import logging
from datetime import datetime

import asyncio
import io
import json
import csv
import hikari
import lightbulb

from filman_discord.utils.filmweb_last10_logic import last10, last_n_media
from filman_discord.utils.filmweb_w2s_logic import MediaType, process_media
from filman_discord.utils.star_counter import star_emoji_counter

tracker_plugin = lightbulb.Plugin("Filmweb")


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
@lightbulb.option(
    "typ",
    "film / serial",
    type=str,
    required=True,
    choices=["film", "serial"],
    default="film",
)
@lightbulb.option("user", "Użytkownik", type=hikari.User, required=False)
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

    media_type = "film" if typ == "film" else "serial"
    last10_parsed = ""

    async with ctx.bot.d.client_session.get(
        "http://filman_server:8000/filmweb/watched",
        params={"discord_id": user.id, "media_type": media_type},
    ) as resp:
        if not resp.ok:
            await ctx.respond(
                f"API zwróciło {resp.status} status :c",
                flags=hikari.MessageFlag.EPHEMERAL,
            )
            return

        media = await resp.json()

        last10_parsed = last10(media, media_type)

    if len(last10_parsed) == 0:
        typ_empty = "filmów" if media_type == "film" else "seriali"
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

    typ = "filmy" if media_type == "film" else "seriale"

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
@lightbulb.option("user5", "Piąty użytkownik", type=hikari.User, required=False)
@lightbulb.option("user4", "Czwarty użytkownik", type=hikari.User, required=False)
@lightbulb.option("user3", "Trzeci użytkownik", type=hikari.User, required=False)
@lightbulb.option("user2", "Drugi użytkownik", type=hikari.User, required=False)
@lightbulb.option("user1", "Pierwszy użytkownik (wymagany)", type=hikari.User, required=True)
@lightbulb.option(
    "common",
    "Losuj tylko z wspólnych elemntów list",
    type=bool,
    required=False,
    autocomplete=False,
)
@lightbulb.option(
    "typ",
    "Wybierz co chcesz losować: film / serial",
    type=str,
    required=True,
    choices=["film", "serial"],
    default="film",
)
@lightbulb.command(
    "w2s",
    "Wylosuj film lub serial z listy 'chcę obejrzeć' dla użytkownika/użytkowników",
    pass_options=True,
)
@lightbulb.implements(lightbulb.SlashSubCommand)
async def w2s_subcommand(
    ctx: lightbulb.SlashContext,
    typ: str,
    user1: hikari.User,
    user2: hikari.User = None,
    user3: hikari.User = None,
    user4: hikari.User = None,
    user5: hikari.User = None,
    common: bool = False,
) -> None:
    users = [user1, user2, user3, user4, user5]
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

    media_type = MediaType.FILM if typ == "film" else MediaType.SERIAL

    await ctx.edit_last_response(content=await process_media(users, common, media_type=media_type), embed=None)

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
@lightbulb.command("export", "eksportuj ocenione filmy i seriale", pass_options=True)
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
    pearson = ratings["pearson_r"]
    pearson_txt = f"{pearson:.2f}" if pearson is not None else "—"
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
            f"Zgodność gustu: **{ratings['agreement_pct']:.1f}%** · Korelacja: **{pearson_txt}**\n"
            f"Czas filmów: **{screen_time}** · Wspólne wyjścia do kina: **{cinema.get('shared_outing_count', 0)}**\n"
            f"Top gatunek: **{top_genre}** · Top aktor: **{top_actor}**\n"
            f"Wspólna watchlista: **{watchlist.get('shared_count', 0)}** tytułów"
            f"{failure_note}"
        ),
        colour=0x38BDF8,
        timestamp=datetime.now().astimezone(),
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


def load(bot: lightbulb.BotApp) -> None:
    bot.add_plugin(tracker_plugin)
