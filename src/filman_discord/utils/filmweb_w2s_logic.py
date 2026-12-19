import asyncio
import logging
import random
from enum import Enum

import requests

from filman_server.database.release import is_unreleased

logger = logging.getLogger(__name__)


class MediaType(Enum):
    FILM = "film"
    SERIAL = "serial"


async def fetch_filmweb_id(user: any) -> str | None:
    logger.debug(f"Fetching Filmweb ID for user: {user.id}")
    try:
        response = await asyncio.to_thread(
            requests.get,
            "http://filman_server:8000/filmweb/user/mapping/get",
            params={"discord_id": user.id},
            timeout=5,
        )
    except requests.RequestException as exc:
        logger.error(f"Error fetching Filmweb ID for user {user.id}: {exc}")
        return None
    if response.status_code == 200:
        filmweb_id = response.json().get("filmweb_id")
        if filmweb_id:
            logger.debug(f"Found Filmweb ID: {filmweb_id} for user: {user.id}")
            return filmweb_id
        else:
            logger.warning(f"No Filmweb ID found for user: {user.id}")
    else:
        logger.error(f"Error fetching Filmweb ID for user: {user.id}, status: {response.status_code}")
    return None


async def fetch_media_to_watch(filmweb_id: str, media_type: MediaType) -> dict[str, any] | None:
    logger.debug(f"Fetching list of media to watch for Filmweb ID: {filmweb_id}")
    try:
        response = await asyncio.to_thread(
            requests.get,
            f"https://www.filmweb.pl/api/v1/user/{filmweb_id}/want2see/{media_type.value}",
            timeout=5,
        )
    except requests.RequestException as exc:
        logger.error(f"Error fetching list of media for Filmweb ID {filmweb_id}: {exc}")
        return None
    if response.status_code == 200:
        return response.json()
    else:
        logger.error(f"Error fetching list of media for Filmweb ID: {filmweb_id}, status: {response.status_code}")
    return None


async def fetch_unreleased(media_id: int) -> bool:
    """True when our database knows the title has not premiered; unknown titles pass."""
    try:
        response = await asyncio.to_thread(
            requests.get, f"http://filman_server:8000/filmweb/media/{media_id}", timeout=5
        )
        if response.status_code != 200:
            return False
        media = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.warning(f"Could not check the premiere of {media_id}: {exc}")
        return False
    return is_unreleased(media.get("release_date"), media.get("year"), media.get("community_votes"))


async def process_media(users: any, draw_common_media: bool = False, media_types: list[MediaType] | None = None) -> str:
    """Draw one title from the users' Filmweb watchlists (films, series or both)."""
    media_types = list(media_types or MediaType)
    mentioned_users = [user.mention for user in users if user is not None]
    logger.debug(f"Users: {mentioned_users}")

    filmweb_ids = {await fetch_filmweb_id(user): user for user in users if user is not None}
    filmweb_ids = {k: v for k, v in filmweb_ids.items() if k is not None}

    # film and series ids are separate number spaces, hence the (type, id) key
    media_to_watch: dict[tuple[str, int], dict[str, any]] = {}
    for filmweb_id, user in filmweb_ids.items():
        for media_type in media_types:
            for media in await fetch_media_to_watch(filmweb_id, media_type) or []:
                media_id = media.get("entity")
                key = (media_type.value, media_id)
                if key not in media_to_watch:
                    url = f"https://www.filmweb.pl/{media_type.value}/x-1-{media_id}"
                    media_to_watch[key] = {"id": media_id, "url": url, "users": set()}
                media_to_watch[key]["users"].add(user.id)

    wanted_shared = bool(draw_common_media)
    pool = [media for media in media_to_watch.values() if (len(media["users"]) > 1) == wanted_shared]
    # draw in random order and take the first title that is already out
    random.shuffle(pool)
    item = None
    for candidate in pool:
        if not await fetch_unreleased(candidate["id"]):
            item = candidate
            break

    if item is None:
        label = {
            (MediaType.FILM,): "filmów",
            (MediaType.SERIAL,): "seriali",
        }.get(tuple(media_types), "filmów ani seriali")
        return f"Brak wspólnych {label}." if wanted_shared else f"Brak {label} do obejrzenia."

    user_mentions = ", ".join(f"<@{user_id}>" for user_id in item["users"])
    return f"{item['url']} z listy {user_mentions}"
