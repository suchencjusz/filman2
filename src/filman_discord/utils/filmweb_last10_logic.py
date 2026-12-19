from filman_discord.utils.star_counter import star_emoji_counter

from datetime import datetime


def last10(media: list, typ: str) -> str:
    """
    Sorts the list of media, adds stars, title and year and returns the last 10 items.
    """
    return last_n_media(media, typ, 10)


def last_n_media(media: list, typ: str, n: int) -> str:
    """
    Sorts the list of media, adds stars, title and year and returns the last n items.
    """
    media = sorted(
        media,
        key=lambda x: datetime.fromisoformat(x["date"]) if x.get("date") else datetime.min,
        reverse=True,
    )

    if len(media) == 0:
        return ""

    if len(media) > n:
        media = media[0:n]

    _to_return = ""
    default_url_typ = "film" if typ in ("film", "movie", "movies") else "serial"

    for m in media:
        media_obj = m["media"]
        # A mixed list carries both kinds, so each row names its own.
        url_typ = {"film": "film", "movie": "film", "serial": "serial", "series": "serial"}.get(
            media_obj.get("media_type"), default_url_typ
        )
        _filmweb_url = f"https://www.filmweb.pl/{url_typ}/x-1-{media_obj['id']}"
        _to_return += f"{star_emoji_counter(m['rate'])} [{media_obj['title']}]({_filmweb_url}) ({media_obj['year']})\n"

    return _to_return