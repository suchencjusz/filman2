import hmac
import logging
import os
from typing import List
from urllib.parse import quote

from fastapi.responses import JSONResponse
import requests
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from fake_useragent import UserAgent

from filman_crawler.tasks.filmweb_auth import INTERNAL_TOKEN_ENV, check_session, parse_remember_me
from filman_server.database import crud, schemas
from filman_server.database.db import get_db

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")

filmweb_router = APIRouter(prefix="/filmweb", tags=["filmweb"])


def _fetch_filmweb_user_id(filmweb_id: str) -> int | None:
    url = f"https://www.filmweb.pl/api/v1/users/{quote(filmweb_id)}/id"
    try:
        response = requests.get(url, headers={"User-Agent": UserAgent().random}, timeout=5)
    except Exception as exc:
        logging.error(f"Error fetching Filmweb user id for {filmweb_id}: {exc}")
        return None

    if response.status_code != 200:
        logging.warning(
            "Filmweb user id lookup failed for %s: HTTP %s",
            filmweb_id,
            response.status_code,
        )
        return None

    try:
        user_id = response.json().get("userId")
        return int(user_id) if user_id is not None else None
    except Exception as exc:
        logging.error(f"Error parsing Filmweb user id response for {filmweb_id}: {exc}")
        return None


#
# FILMWEB SESSION (authenticated access for the full history sync)
#


def require_internal_token(x_filman_internal_token: str | None = Header(default=None)) -> None:
    """Guard endpoints that read or replace the Filmweb session cookie."""
    expected = (os.environ.get(INTERNAL_TOKEN_ENV) or "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail=f"{INTERNAL_TOKEN_ENV} is not configured on the server")
    if not x_filman_internal_token or not hmac.compare_digest(x_filman_internal_token.strip(), expected):
        raise HTTPException(status_code=403, detail="Forbidden")


def _filmweb_session_headers() -> dict:
    try:
        user_agent = UserAgent().random
    except Exception:
        user_agent = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
    return {"User-Agent": user_agent, "x-locale": "pl_PL", "Accept": "application/json"}


def _filmweb_session_status(db: Session) -> schemas.FilmwebSessionStatus:
    setting = crud.get_setting(db, crud.FILMWEB_REMEMBER_ME_SETTING)
    remember_me = setting.value if setting is not None else None
    status = check_session(remember_me, headers=_filmweb_session_headers())
    return schemas.FilmwebSessionStatus(
        **status,
        cookie_updated_at=setting.updated_at if setting is not None and remember_me else None,
    )


@filmweb_router.get(
    "/session/status",
    response_model=schemas.FilmwebSessionStatus,
    summary="Check the Filmweb session",
    description="Live check whether the stored Filmweb cookie still yields a logged-in session (no secrets returned)",
)
def get_filmweb_session_status(db: Session = Depends(get_db)):
    return _filmweb_session_status(db)


@filmweb_router.post(
    "/session/cookie",
    response_model=schemas.FilmwebSessionStatus,
    summary="Store the Filmweb session cookie",
    description="Extract _artuser_prm from pasted cookies, store it and check it (requires the internal token)",
    dependencies=[Depends(require_internal_token)],
)
def set_filmweb_session_cookie(payload: schemas.FilmwebSessionCookieSet, db: Session = Depends(get_db)):
    remember_me = parse_remember_me(payload.cookies)
    if not remember_me:
        raise HTTPException(status_code=422, detail="No _artuser_prm cookie found in the pasted text")

    crud.set_setting(db, crud.FILMWEB_REMEMBER_ME_SETTING, remember_me)
    logging.info("Filmweb session cookie replaced")
    return _filmweb_session_status(db)


@filmweb_router.get(
    "/session/cookie",
    response_model=schemas.FilmwebSessionCookie,
    summary="Read the Filmweb session cookie (crawler only)",
    description="Return the stored _artuser_prm value for the crawler (requires the internal token)",
    dependencies=[Depends(require_internal_token)],
)
def get_filmweb_session_cookie(db: Session = Depends(get_db)):
    setting = crud.get_setting(db, crud.FILMWEB_REMEMBER_ME_SETTING)
    if setting is None or not setting.value:
        raise HTTPException(status_code=404, detail="Filmweb session cookie not set")
    return schemas.FilmwebSessionCookie(remember_me=setting.value)


#
# MEDIA
#


@filmweb_router.get(
    "/media",
    response_model=List[schemas.FilmWebMedia],
    summary="Get all media",
    description="Get all media items, optionally filtered by media_type ('film' or 'serial')",
)
def get_all_media(
    media_type: str | None = None,
    db: Session = Depends(get_db),
):
    return crud.get_all_media(db, media_type=media_type)


@filmweb_router.get(
    "/media/{id}",
    response_model=schemas.FilmWebMedia,
    summary="Get media",
    description="Get media by id",
)
def get_media(
    id: int,
    db: Session = Depends(get_db),
):
    media = crud.get_media_by_id(db, id)
    if media is None:
        raise HTTPException(status_code=404, detail="Media not found")
    return media


@filmweb_router.post(
    "/media",
    response_model=schemas.FilmWebMedia,
    summary="Create or update media",
    description="Updates media in database if it exists, otherwise inserts it",
)
def upsert_media(
    media: schemas.FilmWebMediaCreate,
    db: Session = Depends(get_db),
):
    try:
        return crud.create_or_update_media(db, media)
    except IntegrityError:
        raise HTTPException(status_code=400, detail="Integrity error")


#
# FILMWEB USER MAPPING
#


@filmweb_router.post(
    "/user/mapping/set",
    response_model=schemas.FilmWebUserMapping,
    summary="Set user mapping",
    description="Set user mapping between discord user and filmweb username",
)
def set_user_mapping(
    user_mapping: schemas.FilmWebUserMappingCreate,
    db: Session = Depends(get_db),
):
    if _fetch_filmweb_user_id(user_mapping.filmweb_id) is None:
        raise HTTPException(status_code=404, detail="Filmweb user not found")

    try:
        db_user_mapping = crud.set_filmweb_user_mapping(db, user_mapping)
    except IntegrityError:
        raise HTTPException(status_code=409, detail="User mapping already exists")

    if db_user_mapping is not None:
        # New or changed Filmweb account: pull its complete history once.
        crud.queue_full_sync_for_user(db, db_user_mapping.filmweb_id)
    return db_user_mapping


@filmweb_router.get(
    "/user/mapping/get",
    response_model=schemas.FilmWebUserMapping,
    summary="Get user mapping",
    description="Get user mapping between discord user and filmweb username",
)
def get_user_mapping(
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    db: Session = Depends(get_db),
):
    if user_id is None and filmweb_id is None and discord_id is None:
        raise HTTPException(
            status_code=400,
            detail="At least one of user_id, filmweb_id or discord_id must be provided",
        )

    user_mapping = crud.get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        raise HTTPException(status_code=404, detail="User mapping not found")

    return user_mapping


@filmweb_router.get(
    "/user/mappings",
    response_model=List[schemas.FilmWebUserMappingPublic],
    summary="List all user mappings",
    description="Local database list used by Discord autocomplete for team selection",
)
def get_user_mappings(db: Session = Depends(get_db)):
    return crud.get_filmweb_user_mappings(db)


@filmweb_router.get(
    "/genres",
    response_model=List[str],
    summary="List known genre names",
    description="Distinct genre tag names stored locally, used by Discord autocomplete",
)
def get_genres(db: Session = Depends(get_db)):
    names = set(crud.get_filmweb_tag_names(db, "genre"))
    names.update(crud.get_filmweb_tag_names(db, "genres"))
    return sorted(names, key=str.casefold)


@filmweb_router.delete(
    "/user/mapping/delete",
    response_model=bool,
    summary="Delete user mapping",
    description="Delete user mapping between discord user and filmweb username, and watched movies of this user",
)
def delete_user_mapping(
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    db: Session = Depends(get_db),
):
    if user_id is None and filmweb_id is None and discord_id is None:
        raise HTTPException(
            status_code=400,
            detail="At least one of user_id, filmweb_id or discord_id must be provided",
        )

    user_mapping = crud.delete_filmweb_user_mapping(db, user_id, discord_id, filmweb_id)

    if user_mapping is None:
        raise HTTPException(status_code=404, detail="User mapping not found")

    if user_mapping is False:
        raise HTTPException(status_code=400, detail="User mapping not deleted")

    return user_mapping


#
# WATCHED
#


@filmweb_router.post(
    "/watched",
    response_model=schemas.FilmWebUserWatched,
    summary="Add or update watched media by user",
    description="Add or update watched media by user; creates base FilmWebMedia record if missing",
)
def upsert_watched(
    user_watched: schemas.FilmWebUserWatchedCreate,
    db: Session = Depends(get_db),
):
    try:
        db_watched = crud.create_or_update_user_watched(db, user_watched)
        crud.queue_metadata_for_media_ids(
            db,
            [user_watched.id_media],
            media_type=user_watched.media_type,
        )
        return db_watched
    except IntegrityError:
        raise HTTPException(status_code=400, detail="Integrity error")


@filmweb_router.post(
    "/watched/sync",
    response_model=schemas.FilmWebUserWatchedSyncResult,
    summary="Synchronize a user's complete watched history",
    description=(
        "Silently insert titles missing from the user's watched history (no Discord notifications), "
        "update changed rates and optionally remove titles deleted on Filmweb"
    ),
)
def sync_watched(
    payload: schemas.FilmWebUserWatchedSync,
    db: Session = Depends(get_db),
):
    try:
        synced = crud.sync_user_watched(db, payload)
    except IntegrityError:
        raise HTTPException(status_code=400, detail="Integrity error")

    if synced is None:
        raise HTTPException(status_code=404, detail="User mapping not found")

    result, created_ids = synced
    if created_ids:
        # Fetch comments/favorites/cinema flags of the new titles right away
        # instead of waiting for the 6-hourly refresh rotation.
        crud.queue_watched_refresh_for_user(db, payload.filmweb_id, payload.media_type)
        crud.queue_metadata_for_media_ids(db, created_ids, media_type=payload.media_type)
    return result


@filmweb_router.get(
    "/watched",
    response_model=List[schemas.FilmWebUserWatched],
    summary="Get watched media by user",
    description="Get watched media by user_id, filmweb_id or discord_id, optionally filtered by media_type",
)
def get_watched(
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    media_type: str | None = None,
    db: Session = Depends(get_db),
):
    if user_id is None and filmweb_id is None and discord_id is None:
        raise HTTPException(
            status_code=400,
            detail="At least one of user_id, filmweb_id or discord_id must be provided",
        )

    watched = crud.get_user_watched(db, user_id=user_id, filmweb_id=filmweb_id, discord_id=discord_id, media_type=media_type)
    if watched is None:
        raise HTTPException(status_code=404, detail="User has no watched media")
    return watched


@filmweb_router.get(
    "/watched_ids",
    response_model=List[int],
    summary="Get ids of watched media",
    description="Media ids only - used by the crawler to detect new votes without loading the history",
)
def get_watched_ids(
    filmweb_id: str,
    media_type: str | None = None,
    db: Session = Depends(get_db),
):
    media_ids = crud.get_user_watched_ids(db, filmweb_id, media_type=media_type)
    if media_ids is None:
        raise HTTPException(status_code=404, detail="User has no watched media")
    return media_ids


@filmweb_router.get(
    "/watched/{filmweb_id}",
    response_model=List[schemas.FilmWebUserWatched],
    summary="Get watched media by filmweb_id",
    description="Get watched media for a given filmweb_id, optionally filtered by media_type",
)
def get_watched_by_filmweb_id(
    filmweb_id: str,
    media_type: str | None = None,
    db: Session = Depends(get_db),
):
    watched = crud.get_user_watched(db, filmweb_id=filmweb_id, media_type=media_type)
    if watched is None:
        raise HTTPException(status_code=404, detail="User has no watched media")
    return watched


@filmweb_router.get(
    "/watched/{filmweb_id}/{id_media}",
    response_model=schemas.FilmWebUserWatched,
    summary="Get single watched media item",
    description="Get a single watched media item for a user by filmweb_id and id_media",
)
def get_watched_item(
    filmweb_id: str,
    id_media: int,
    db: Session = Depends(get_db),
):
    watched_item = crud.get_user_watched_item(db, filmweb_id=filmweb_id, id_media=id_media)
    if watched_item is None:
        raise HTTPException(status_code=404, detail="Watched media item not found")
    return watched_item


@filmweb_router.patch(
    "/watched/{filmweb_id}/{id_media}",
    response_model=schemas.FilmWebUserWatched,
    summary="Update seen_in_cinema for watched media item",
    description="Update the seen_in_cinema flag for a single watched media item",
)
def update_watched_cinema(
    filmweb_id: str,
    id_media: int,
    payload: schemas.FilmWebUserWatchedCinemaUpdate,
    db: Session = Depends(get_db),
):
    watched_item = crud.update_user_watched_cinema(
        db,
        filmweb_id=filmweb_id,
        id_media=id_media,
        seen_in_cinema=payload.seen_in_cinema,
    )
    if watched_item is None:
        raise HTTPException(status_code=404, detail="Watched item not found")
    return watched_item


@filmweb_router.delete(
    "/watched/{filmweb_id}/{id_media}",
    response_model=bool,
    summary="Delete watched media item",
    description="Delete a single watched media item for a user",
)
def delete_watched_item(
    filmweb_id: str,
    id_media: int,
    db: Session = Depends(get_db),
):
    deleted = crud.delete_user_watched_by_id(db, filmweb_id=filmweb_id, id_media=id_media)
    if not deleted:
        raise HTTPException(status_code=404, detail="Watched media item not found")
    return True


@filmweb_router.delete(
    "/watched/{filmweb_id}",
    response_model=bool,
    summary="Delete all watched media for user",
    description="Delete all watched media for a user, optionally filtered by media_type",
)
def delete_watched_all(
    filmweb_id: str,
    media_type: str | None = None,
    db: Session = Depends(get_db),
):
    deleted = crud.delete_user_watched_all(db, filmweb_id=filmweb_id, media_type=media_type)
    if not deleted:
        raise HTTPException(status_code=404, detail="User mapping not found")
    return True


#
# WATCHLIST
#


@filmweb_router.post(
    "/watchlist",
    response_model=schemas.FilmWebUserWatchlist,
    summary="Add or update watchlist item",
    description="Add or update a watchlist item for a user; creates base FilmWebMedia record if missing",
)
def upsert_watchlist(
    item: schemas.FilmWebUserWatchlistCreate,
    db: Session = Depends(get_db),
):
    try:
        return crud.upsert_user_watchlist(db, item)
    except IntegrityError:
        raise HTTPException(status_code=400, detail="Integrity error")


@filmweb_router.post(
    "/watchlist/sync",
    response_model=int,
    summary="Synchronize a user watchlist",
    description="Replace a user's watchlist for one media type and remove titles deleted on Filmweb",
)
def sync_watchlist(
    payload: schemas.FilmWebUserWatchlistSync,
    db: Session = Depends(get_db),
):
    sync_items = [
        {
            "id_media": item.id_media,
            "priority": item.priority,
            "date": item.date,
        }
        for item in payload.items
    ]
    synced_count = crud.sync_user_watchlist(
        db,
        filmweb_id=payload.filmweb_id,
        media_type=payload.media_type,
        media_ids=payload.media_ids,
        items=sync_items,
        allow_empty=payload.allow_empty,
    )
    if synced_count is None:
        raise HTTPException(status_code=404, detail="User mapping not found")

    media_ids = {int(media_id) for media_id in payload.media_ids} | {
        item.id_media for item in payload.items
    }
    crud.queue_metadata_for_media_ids(db, media_ids, media_type=payload.media_type)

    return synced_count


@filmweb_router.get(
    "/watchlist/{filmweb_id}",
    response_model=List[schemas.FilmWebUserWatchlist],
    summary="Get user watchlist",
    description="Get watchlist items for a user by filmweb_id, optionally filtered by media_type",
)
def get_watchlist(
    filmweb_id: str,
    media_type: str | None = None,
    db: Session = Depends(get_db),
):
    watchlist = crud.get_user_watchlist(db, filmweb_id=filmweb_id, media_type=media_type)
    if watchlist is None:
        raise HTTPException(status_code=404, detail="User watchlist not found")
    return watchlist


@filmweb_router.delete(
    "/watchlist/{filmweb_id}/{id_media}",
    response_model=bool,
    summary="Delete watchlist item",
    description="Delete a single watchlist item for a user",
)
def delete_watchlist_item(
    filmweb_id: str,
    id_media: int,
    db: Session = Depends(get_db),
):
    deleted = crud.delete_user_watchlist_item(db, filmweb_id=filmweb_id, id_media=id_media)
    if not deleted:
        raise HTTPException(status_code=404, detail="Watchlist item not found")
    return True


#
# WATCHED REFRESH ROTATION
#


@filmweb_router.get(
    "/user/watched/stale",
    response_model=List[int],
    summary="List least recently refreshed watched media ids",
    description=(
        "Return media ids of a user's watched items that were refreshed the longest time ago "
        "(items never refreshed first). Used by the crawler to silently refresh old ratings, "
        "comments, favorites and cinema flags."
    ),
)
def get_stale_watched_media_ids(
    filmweb_id: str,
    media_type: str = "film",
    limit: int = Query(20, ge=1, le=200),
    never_refreshed: bool = False,
    db: Session = Depends(get_db),
):
    return crud.get_stale_user_watched_media_ids(
        db,
        filmweb_id=filmweb_id,
        media_type=media_type,
        limit=limit,
        never_refreshed_only=never_refreshed,
    )


#
# WATCHED EXPORT
#


def _grouped_export_tags(media) -> dict:
    """Group FilmWebMedia tags into the export payload buckets."""
    groups = {
        "actors": [],
        "directors": [],
        "genres": [],
        "countries": [],
        "awards": [],
        "by_type": {},
        "entities": {
            "actors": [],
            "directors": [],
            "genres": [],
            "countries": [],
            "awards": [],
        },
    }
    mapping = {
        "actor": "actors",
        "actors": "actors",
        "director": "directors",
        "directors": "directors",
        "creator": "directors",
        "creators": "directors",
        "genre": "genres",
        "genres": "genres",
        "country": "countries",
        "countries": "countries",
        "award": "awards",
        "awards": "awards",
    }
    for tag in getattr(media, "tags", None) or []:
        tag_type = str(getattr(tag, "type", "") or "").lower()
        name = getattr(tag, "name", None)
        if not name:
            continue
        groups["by_type"].setdefault(tag_type, [])
        if name not in groups["by_type"][tag_type]:
            groups["by_type"][tag_type].append(name)
        bucket = mapping.get(tag_type)
        if bucket:
            if name not in groups[bucket]:
                groups[bucket].append(name)
            entity = {"id": getattr(tag, "external_id", None), "name": name}
            if entity not in groups["entities"][bucket]:
                groups["entities"][bucket].append(entity)
    return groups


def _base_media_export(media) -> dict:
    return {
        "id": media.id,
        "media_type": media.media_type,
        "sub_type": media.sub_type,
        "title": media.title,
        "original_title": media.original_title,
        "international_title": media.international_title,
        "synopsis": media.synopsis,
        "year": media.year,
        "end_year": media.end_year,
        "other_year": media.end_year,
        "release_date": media.release_date.isoformat() if media.release_date else None,
        "duration": media.duration,
        "episodes_count": media.episodes_count,
        "seasons_count": media.seasons_count,
        "poster_url": media.poster_url,
        "cover_url": media.cover_url,
        "site_recommends": bool(media.site_recommends),
        "community_rate": media.community_rate,
        "community_votes": media.community_votes,
        "want_to_see_count": media.want_to_see_count,
        "critics_rate": media.critics_rate,
        "critics_votes": media.critics_votes,
        "tags": _grouped_export_tags(media),
    }


@filmweb_router.get(
    "/user/watched/export",
    summary="Export user watched movies and series",
    description=(
        "Export all watched movies and series for a user as JSON, including full media "
        "metadata, grouped tags and the user's watchlist"
    ),
)
def export_user_watched(
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    db: Session = Depends(get_db),
):
    watched = crud.get_user_watched_with_media(
        db, user_id=user_id, filmweb_id=filmweb_id, discord_id=discord_id
    )

    if not watched:
        raise HTTPException(status_code=404, detail="No watched media found for user")

    watchlist = crud.get_user_watchlist_with_media(
        db, user_id=user_id, filmweb_id=filmweb_id, discord_id=discord_id
    ) or []

    movies = [w for w in watched if w.media is not None and w.media.media_type == "film"]
    series = [w for w in watched if w.media is not None and w.media.media_type == "serial"]

    def serialize_watched(m, item_type: str):
        return {
            **_base_media_export(m.media),
            "type": item_type,
            "user_rate": m.rate,
            "user_comment": m.comment,
            "comment": m.comment,
            "favorite": m.favorite,
            "seen_in_cinema": bool(m.seen_in_cinema),
            "date_watched": m.date.isoformat() if m.date else None,
        }

    def serialize_watchlist(item):
        return {
            **_base_media_export(item.media),
            "type": "series" if item.media.media_type == "serial" else "movie",
            "priority": item.priority,
            "date": item.date.isoformat() if item.date else None,
        }

    serialized_movies = [serialize_watched(m, "movie") for m in movies]
    serialized_series = [serialize_watched(s, "series") for s in series]
    serialized_watchlist = [serialize_watchlist(item) for item in watchlist if item.media is not None]

    data = {
        "movies": serialized_movies,
        "series": serialized_series,
        "items": serialized_movies + serialized_series,
        "watchlist": serialized_watchlist,
        "total_movies": len(movies),
        "total_series": len(series),
        "total_watchlist": len(serialized_watchlist),
    }

    return JSONResponse(
        content=data,
        media_type="application/json; charset=utf-8",
    )