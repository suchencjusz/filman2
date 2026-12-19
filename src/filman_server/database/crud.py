import logging
import os
from datetime import datetime, timedelta
from typing import Any, Iterable

from sqlalchemy import and_, case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from . import metadata_ttl, models, schemas

#
# USERS
#

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")


def get_user(
    db: Session,
    id: int | None,
    filmweb_id: str | None,
    discord_id: int | None,
) -> models.User | None:
    if id:
        return db.query(models.User).filter(models.User.id == id).first()
    elif filmweb_id:
        return (
            db.query(models.User)
            .join(models.FilmWebUserMapping)
            .filter(models.FilmWebUserMapping.filmweb_id == filmweb_id)
            .first()
        )
    elif discord_id:
        return db.query(models.User).filter(models.User.discord_id == discord_id).first()
    else:
        return None


def get_users(db: Session):
    return db.query(models.User).all()


def create_user(
    db: Session,
    user: schemas.UserCreate,
) -> models.User:
    db_user = models.User(discord_id=user.discord_id)
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user


def get_user_destinations(
    db: Session,
    user_id: int | None,
    discord_user_id: int | None,
) -> list[models.DiscordDestinations] | None:
    user = get_user(db, user_id, None, discord_user_id)

    if user is None:
        return None

    return db.query(models.DiscordDestinations).filter_by(user_id=user.id).all()


def get_user_destinations_channels(
    db: Session,
    user_id: int | None,
    discord_user_id: int | None,
) -> list[int]:
    # DiscordDestinations has no discord_user_id column, so the discord id has to be
    # resolved through the users table first (see get_user_destinations).
    user = get_user(db, user_id, None, discord_user_id)

    if user is None:
        return []

    return [
        channel_id
        for (channel_id,) in db.query(models.DiscordGuilds.discord_channel_id)
        .join(
            models.DiscordDestinations,
            models.DiscordDestinations.discord_guild_id == models.DiscordGuilds.discord_guild_id,
        )
        .filter(models.DiscordDestinations.user_id == user.id)
        .all()
    ]


# It is used to check if user is in discord guild only for that!
def get_user_destination(
    db: Session,
    user_id: int | None,
    discord_user_id: int | None,
    discord_guild_id: int,
) -> models.DiscordDestinations | None:
    user = get_user(db, user_id, None, discord_user_id)

    if user is None:
        return None

    return db.query(models.DiscordDestinations).filter_by(user_id=user.id, discord_guild_id=discord_guild_id).first()


def set_user_destination(
    db: Session,
    user_id: int,
    discord_guild_id: int,
) -> models.DiscordDestinations:
    db_dest = db.query(models.DiscordDestinations).filter_by(user_id=user_id, discord_guild_id=discord_guild_id).first()

    if db_dest is None:
        db_dest = models.DiscordDestinations(user_id=user_id, discord_guild_id=discord_guild_id)
        db.add(db_dest)
    else:
        db_dest.discord_guild_id = discord_guild_id

    db.commit()
    db.refresh(db_dest)

    return db_dest


def delete_user_destination(
    db: Session,
    user_id: int | None,
    discord_user_id: int | None,
    discord_guild_id: int,
) -> models.DiscordDestinations | None:
    user = get_user(db, user_id, None, discord_user_id)

    if user is None:
        return None

    db_dest = db.query(models.DiscordDestinations).filter_by(user_id=user.id, discord_guild_id=discord_guild_id).first()

    if db_dest is None:
        return None

    db.delete(db_dest)
    db.commit()

    return db_dest


def delete_user_destinations(
    db: Session,
    user_id: int | None,
    discord_user_id: int | None,
) -> models.DiscordDestinations | None:
    for dest in get_user_destinations(db, user_id, discord_user_id) or []:
        delete_user_destination(db, user_id, discord_user_id, dest.discord_guild_id)

    return None

    # destinations = db.query(models.DiscordDestinations).filter(models.DiscordDestinations.user_id == user_id)
    # destinations.delete()
    # db.commit()


#
# DISCORD
#


def get_guild(db: Session, discord_guild_id: int):
    return db.query(models.DiscordGuilds).filter(models.DiscordGuilds.discord_guild_id == discord_guild_id).first()


def get_guild_members(db: Session, discord_guild_id: int) -> list[schemas.User]:
    return (
        db.query(models.User)
        .join(models.DiscordDestinations)
        .filter(models.DiscordDestinations.discord_guild_id == discord_guild_id)
        .all()
    )


# set = create
def set_guild(db: Session, guild: schemas.DiscordGuildsCreate):
    db_guild = get_guild(db, guild.discord_guild_id)
    if db_guild is None:
        return create_guild(db, guild)
    db_guild.discord_channel_id = guild.discord_channel_id
    db.commit()
    db.refresh(db_guild)
    return db_guild


def create_guild(db: Session, guild: schemas.DiscordGuildsCreate):
    # db_guild = models.DiscordGuilds(**guild.model_dump())
    db_guild = models.DiscordGuilds(
        discord_guild_id=guild.discord_guild_id,
        discord_channel_id=guild.discord_channel_id,
    )

    db.add(db_guild)
    db.commit()
    db.refresh(db_guild)
    return db_guild


# should by called when bot leaves discord server
# also should remove connected destinations
def delete_guild(db: Session, discord_guild_id: int):
    db_guild = get_guild(db, discord_guild_id)
    if db_guild is None:
        return None

    # delete all connected destinations
    db.query(models.DiscordDestinations).filter(
        models.DiscordDestinations.discord_guild_id == discord_guild_id
    ).delete()

    db.delete(db_guild)
    db.commit()

    return db_guild


def get_guilds(db: Session):
    return db.query(models.DiscordGuilds).all()


#
# FILMWEB MEDIA & TAGS
#


def get_media_by_id(db: Session, media_id: int) -> models.FilmWebMedia | None:
    return db.query(models.FilmWebMedia).filter(models.FilmWebMedia.id == media_id).first()


def get_all_media(db: Session, media_type: str | None = None) -> list[models.FilmWebMedia]:
    query = db.query(models.FilmWebMedia)
    if media_type is not None:
        query = query.filter(models.FilmWebMedia.media_type == media_type)
    return query.all()


def upsert_media_tags(
    db: Session,
    db_media: models.FilmWebMedia,
    tags: list[schemas.FilmWebTagBase],
) -> None:
    """Upsert FilmWebTag records by (type, external_id) and sync db_media.tags."""
    resolved_tags: list[models.FilmWebTag] = []
    for tag_data in tags:
        if tag_data.external_id is not None:
            db_tag = (
                db.query(models.FilmWebTag)
                .filter(
                    models.FilmWebTag.type == tag_data.type,
                    models.FilmWebTag.external_id == tag_data.external_id,
                )
                .first()
            )
        else:
            db_tag = (
                db.query(models.FilmWebTag)
                .filter(
                    models.FilmWebTag.type == tag_data.type,
                    models.FilmWebTag.external_id.is_(None),
                    models.FilmWebTag.name == tag_data.name,
                )
                .first()
            )

        if db_tag is None:
            db_tag = models.FilmWebTag(
                type=tag_data.type,
                external_id=tag_data.external_id,
                name=tag_data.name,
            )
            db.add(db_tag)
            db.flush()
        else:
            db_tag.name = tag_data.name

        resolved_tags.append(db_tag)

    db_media.tags = resolved_tags


def create_or_update_media(
    db: Session,
    media: schemas.FilmWebMediaCreate | schemas.FilmWebMediaBase,
) -> models.FilmWebMedia:
    """Create or update a FilmWebMedia record by id, optionally syncing tags."""
    db_media = get_media_by_id(db, media.id)
    media_fields = media.model_dump(exclude={"tags"})

    if db_media is None:
        db_media = models.FilmWebMedia(**media_fields)
        db.add(db_media)
        db.flush()
    else:
        for key, value in media_fields.items():
            # the premiere date needs an extra request, so a payload without it keeps the stored one
            if key != "id" and not (key == "release_date" and value is None):
                setattr(db_media, key, value)

    tags = getattr(media, "tags", None)
    if tags:
        upsert_media_tags(db, db_media, tags)

    db.commit()
    db.refresh(db_media)
    return db_media


def queue_metadata_for_media_ids(
    db: Session,
    media_ids: Iterable[int],
    media_type: str,
) -> bool:
    """Queue metadata scraping for titles that still lack title, poster or metadata."""
    task_type = (
        schemas.TaskTypes.SCRAP_FILMWEB_SERIES
        if media_type == "serial"
        else schemas.TaskTypes.SCRAP_FILMWEB_MOVIE
    )
    wanted = {int(media_id) for media_id in media_ids}
    known = {}
    if wanted:
        known = {
            row.id: row
            for row in db.query(models.FilmWebMedia).filter(models.FilmWebMedia.id.in_(wanted)).all()
        }
    missing_jobs: list[str] = []
    for media_id in wanted:
        media = known.get(media_id)
        needs_metadata = (
            media is None
            or media.metadata_updated_at is None
            or not media.title
            or str(media.title).startswith("Media #")
            or not media.poster_url
        )
        if needs_metadata:
            missing_jobs.append(str(media_id))
    return _create_bulk_tasks(db, task_type, missing_jobs)


def _ensure_base_media(
    db: Session,
    id_media: int,
    media_type: str = "film",
    title: str | None = None,
    year: int | None = None,
    end_year: int | None = None,
    poster_url: str | None = None,
) -> models.FilmWebMedia:
    """Ensure a base FilmWebMedia record exists before inserting watched/watchlist rows."""
    db_media = get_media_by_id(db, id_media)
    if db_media is not None:
        return db_media

    db_media = models.FilmWebMedia(
        id=id_media,
        media_type=media_type,
        title=title or f"Media #{id_media}",
        year=year,
        end_year=end_year,
        poster_url=poster_url,
        metadata_updated_at=None,
    )
    try:
        with db.begin_nested():
            db.add(db_media)
            db.flush()
    except IntegrityError:
        # Another crawler worker inserted the same media id concurrently.
        db_media = get_media_by_id(db, id_media)
        if db_media is None:
            raise
    return db_media


#
# FILMWEB WATCHED
#

# FILMWEB USER MAPPING


def get_filmweb_user_mapping(
    db: Session,
    user_id: int | None,
    filmweb_id: str | None,
    discord_id: int | None,
) -> models.FilmWebUserMapping | None:
    user = get_user(db, user_id, filmweb_id, discord_id)

    if user is None:
        return None

    return db.query(models.FilmWebUserMapping).filter(models.FilmWebUserMapping.user_id == user.id).first()


# sets filmweb user nickname to corelate with discord user (main user in db)
def get_filmweb_user_mappings(db: Session) -> list[dict[str, Any]]:
    """Return every Filmweb mapping together with its Discord owner id."""
    rows = (
        db.query(models.FilmWebUserMapping, models.User.discord_id)
        .join(models.User, models.User.id == models.FilmWebUserMapping.user_id)
        .order_by(models.FilmWebUserMapping.id.asc())
        .all()
    )
    return [
        {
            "user_id": mapping.user_id,
            "discord_id": discord_id,
            "filmweb_id": mapping.filmweb_id,
        }
        for mapping, discord_id in rows
        if mapping.filmweb_id
    ]


def get_filmweb_tag_names(db: Session, tag_type: str) -> list[str]:
    """Return distinct tag names of one type (e.g. all genre names)."""
    rows = (
        db.query(models.FilmWebTag.name)
        .filter(models.FilmWebTag.type == tag_type)
        .distinct()
        .order_by(models.FilmWebTag.name.asc())
        .all()
    )
    return [str(row[0]) for row in rows if row and row[0]]


def set_filmweb_user_mapping(
    db: Session, mapping: schemas.FilmWebUserMappingCreate
) -> models.FilmWebUserMapping | None:
    user = get_user(db, mapping.user_id, None, None)

    if user is None:
        return None

    db_mapping = db.query(models.FilmWebUserMapping).filter_by(user_id=user.id).first()

    # creates
    if db_mapping is None:
        db_mapping = models.FilmWebUserMapping(user_id=user.id, filmweb_id=mapping.filmweb_id)
        db.add(db_mapping)
    # updates
    else:
        db_mapping.filmweb_id = mapping.filmweb_id

    db.commit()
    db.refresh(db_mapping)

    return db_mapping


def delete_filmweb_user_mapping(
    db: Session,
    user_id: int | None,
    discord_id: int | None,
    filmweb_id: str | None,
) -> bool | None:
    user = get_user(db, user_id, filmweb_id, discord_id)

    if user is None:
        logging.debug(f"User not found for user_id {user_id} and filmweb_id {filmweb_id}")
        return False

    db_mapping = db.query(models.FilmWebUserMapping).filter(models.FilmWebUserMapping.user_id == user.id).first()

    if db_mapping is None:
        logging.debug(f"Mapping not found for user {user.id} and filmweb_id {filmweb_id}")
        return None

    db.delete(db_mapping)
    db.commit()

    return True


#
# APP SETTINGS
#

FILMWEB_REMEMBER_ME_SETTING = "filmweb_remember_me_cookie"


def get_setting(db: Session, key: str) -> models.AppSetting | None:
    return db.get(models.AppSetting, key)


def set_setting(db: Session, key: str, value: str | None) -> models.AppSetting:
    setting = db.get(models.AppSetting, key)
    if setting is None:
        setting = models.AppSetting(key=key, value=value, updated_at=datetime.now())
        db.add(setting)
    else:
        setting.value = value
        setting.updated_at = datetime.now()
    db.commit()
    db.refresh(setting)
    return setting


#
# FILMWEB USER WATCHED
#


def create_or_update_user_watched(
    db: Session,
    user_watched: schemas.FilmWebUserWatchedCreate,
) -> models.FilmWebUserWatched:
    """Create or update a user watched record, creating base FilmWebMedia if missing.

    ``updated_at`` is always set to the current time, even when none of the
    rating/comment/flag values changed, so the record moves to the end of the
    silent refresh rotation queue handled by the crawler.
    """
    _ensure_base_media(
        db,
        id_media=user_watched.id_media,
        media_type=user_watched.media_type,
        title=user_watched.title,
        year=user_watched.year,
        end_year=user_watched.end_year,
        poster_url=user_watched.poster_url,
    )

    db_watched = (
        db.query(models.FilmWebUserWatched)
        .filter(
            models.FilmWebUserWatched.filmweb_id == user_watched.filmweb_id,
            models.FilmWebUserWatched.id_media == user_watched.id_media,
        )
        .first()
    )

    refreshed_at = datetime.now()

    if db_watched is None:
        db_watched = models.FilmWebUserWatched(
            id_media=user_watched.id_media,
            filmweb_id=user_watched.filmweb_id,
            date=user_watched.date,
            rate=user_watched.rate,
            comment=user_watched.comment,
            favorite=user_watched.favorite,
            seen_in_cinema=user_watched.seen_in_cinema,
            updated_at=refreshed_at,
        )
        db.add(db_watched)
    else:
        db_watched.date = user_watched.date
        db_watched.rate = user_watched.rate
        db_watched.comment = user_watched.comment
        db_watched.favorite = user_watched.favorite
        db_watched.seen_in_cinema = user_watched.seen_in_cinema
        db_watched.updated_at = refreshed_at

    db.commit()
    db.refresh(db_watched)
    return db_watched


def get_stale_user_watched_media_ids(
    db: Session,
    filmweb_id: str,
    media_type: str = "film",
    limit: int = 20,
    never_refreshed_only: bool = False,
) -> list[int]:
    """Return media ids of watched items refreshed the longest time ago.

    Ordering is "never refreshed first, then oldest refresh first". MariaDB 10.6
    does not support ``NULLS FIRST``, so the NULL grouping is expressed with a
    ``CASE`` expression that works on both MariaDB and SQLite. With
    ``never_refreshed_only`` only rows whose details were never fetched (e.g.
    inserted by the full history sync) are returned.
    """
    if limit <= 0:
        return []

    query = (
        db.query(models.FilmWebUserWatched.id_media)
        .join(models.FilmWebMedia, models.FilmWebMedia.id == models.FilmWebUserWatched.id_media)
        .filter(
            models.FilmWebUserWatched.filmweb_id == filmweb_id,
            models.FilmWebMedia.media_type == media_type,
        )
    )
    if never_refreshed_only:
        query = query.filter(models.FilmWebUserWatched.updated_at.is_(None))

    rows = (
        query
        .order_by(
            case((models.FilmWebUserWatched.updated_at.is_(None), 0), else_=1),
            models.FilmWebUserWatched.updated_at.asc(),
            models.FilmWebUserWatched.id_media.asc(),
        )
        .limit(limit)
        .all()
    )

    return [int(row[0]) for row in rows]


def sync_user_watched(
    db: Session,
    payload: schemas.FilmWebUserWatchedSync,
) -> tuple[schemas.FilmWebUserWatchedSyncResult, list[int]] | None:
    """Mirror a user's complete Filmweb watched history for one media type.

    Missing titles are inserted with ``updated_at = NULL`` so the silent refresh
    rotation fetches their comment/favorite/cinema details first. Existing rows
    only get their rate updated (and a date filled in when missing); ``updated_at``
    is left untouched. Titles absent from the payload are deleted only when
    ``remove_missing`` is set and the payload is not empty.

    Returns ``(result, created_media_ids)`` or ``None`` when the user is unknown.
    """
    user_mapping = get_filmweb_user_mapping(db, None, payload.filmweb_id, None)
    if user_mapping is None:
        return None

    filmweb_id = user_mapping.filmweb_id
    media_type = "serial" if payload.media_type in {"serial", "series"} else "film"
    items_by_id = {int(item.id_media): item for item in payload.items}
    wanted_ids = set(items_by_id)
    result = schemas.FilmWebUserWatchedSyncResult(total=len(wanted_ids))

    existing_rows = (
        db.query(models.FilmWebUserWatched).filter(models.FilmWebUserWatched.filmweb_id == filmweb_id).all()
    )
    existing_by_id = {row.id_media: row for row in existing_rows}

    known_media_ids = set()
    if wanted_ids:
        known_media_ids = {
            media_id
            for (media_id,) in db.query(models.FilmWebMedia.id)
            .filter(models.FilmWebMedia.id.in_(wanted_ids))
            .all()
        }

    created_ids: list[int] = []
    for media_id, item in items_by_id.items():
        if media_id not in known_media_ids:
            _ensure_base_media(db, id_media=media_id, media_type=media_type)

        db_row = existing_by_id.get(media_id)
        if db_row is None:
            db.add(
                models.FilmWebUserWatched(
                    id_media=media_id,
                    filmweb_id=filmweb_id,
                    date=item.date,
                    rate=item.rate,
                    comment=None,
                    favorite=None,
                    seen_in_cinema=False,
                )
            )
            created_ids.append(media_id)
            continue

        changes = {}
        if item.rate is not None and db_row.rate != item.rate:
            changes[models.FilmWebUserWatched.rate] = item.rate
        if item.date is not None and db_row.date is None:
            changes[models.FilmWebUserWatched.date] = item.date
        if changes:
            # Pass updated_at explicitly so the column's ``onupdate`` does not mark the
            # row as refreshed: comments/favorites still come from the refresh rotation.
            changes[models.FilmWebUserWatched.updated_at] = db_row.updated_at
            db.query(models.FilmWebUserWatched).filter(
                models.FilmWebUserWatched.filmweb_id == filmweb_id,
                models.FilmWebUserWatched.id_media == media_id,
            ).update(changes, synchronize_session=False)
            result.updated += 1

    if payload.remove_missing and wanted_ids:
        stale_ids = [
            media_id
            for (media_id,) in db.query(models.FilmWebUserWatched.id_media)
            .join(models.FilmWebMedia, models.FilmWebMedia.id == models.FilmWebUserWatched.id_media)
            .filter(
                models.FilmWebUserWatched.filmweb_id == filmweb_id,
                models.FilmWebMedia.media_type == media_type,
            )
            .all()
            if media_id not in wanted_ids
        ]
        for media_id in stale_ids:
            db.delete(existing_by_id[media_id])
        result.removed = len(stale_ids)

    if created_ids:
        # The column default stamps new rows with "now"; reset them to NULL so the
        # silent refresh rotation fetches their details first.
        db.flush()
        db.query(models.FilmWebUserWatched).filter(
            models.FilmWebUserWatched.filmweb_id == filmweb_id,
            models.FilmWebUserWatched.id_media.in_(created_ids),
        ).update({models.FilmWebUserWatched.updated_at: None}, synchronize_session=False)

    db.commit()
    result.created = len(created_ids)
    return result, created_ids


def update_user_watched_cinema(
    db: Session,
    filmweb_id: str,
    id_media: int,
    seen_in_cinema: bool,
) -> models.FilmWebUserWatched | None:
    """Update seen_in_cinema flag on a watched media item."""
    db_watched = (
        db.query(models.FilmWebUserWatched)
        .filter(
            models.FilmWebUserWatched.filmweb_id == filmweb_id,
            models.FilmWebUserWatched.id_media == id_media,
        )
        .first()
    )
    if db_watched is None:
        return None

    db_watched.seen_in_cinema = seen_in_cinema
    db.commit()
    db.refresh(db_watched)
    return db_watched


def get_user_watched(
    db: Session,
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    media_type: str | None = None,
) -> list[models.FilmWebUserWatched] | None:
    user_mapping = get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        return None

    # The response nests media and tags, so load them up front instead of per row.
    query = (
        db.query(models.FilmWebUserWatched)
        .options(joinedload(models.FilmWebUserWatched.media).selectinload(models.FilmWebMedia.tags))
        .filter(models.FilmWebUserWatched.filmweb_id == user_mapping.filmweb_id)
    )
    if media_type is not None:
        query = query.join(models.FilmWebMedia).filter(models.FilmWebMedia.media_type == media_type)

    return query.all()


def get_user_watched_ids(db: Session, filmweb_id: str, media_type: str | None = None) -> list[int] | None:
    """Media ids of a user's watched titles; None when the user is not mapped."""
    user_mapping = get_filmweb_user_mapping(db, None, filmweb_id, None)
    if user_mapping is None:
        return None

    query = db.query(models.FilmWebUserWatched.id_media).filter(
        models.FilmWebUserWatched.filmweb_id == user_mapping.filmweb_id
    )
    if media_type is not None:
        query = query.join(
            models.FilmWebMedia, models.FilmWebMedia.id == models.FilmWebUserWatched.id_media
        ).filter(models.FilmWebMedia.media_type == media_type)

    return [row.id_media for row in query.all()]


def get_user_watched_with_media(
    db: Session,
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    media_type: str | None = None,
) -> list[models.FilmWebUserWatched] | None:
    """Load a user's watched rows with media and tags eagerly loaded.

    ``selectinload`` avoids the N+1 query problem when exporting hundreds of
    titles (one query for watched rows, one for media, one for tags) on both
    MariaDB and SQLite.
    """
    user_mapping = get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        return None

    query = (
        db.query(models.FilmWebUserWatched)
        .options(
            joinedload(models.FilmWebUserWatched.media).selectinload(models.FilmWebMedia.tags)
        )
        .filter(models.FilmWebUserWatched.filmweb_id == user_mapping.filmweb_id)
    )
    if media_type is not None:
        query = query.join(models.FilmWebMedia).filter(models.FilmWebMedia.media_type == media_type)

    return query.all()


def get_user_watchlist_with_media(
    db: Session,
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    media_type: str | None = None,
) -> list[models.FilmWebUserWatchlist] | None:
    """Load a user's watchlist rows with media and tags eagerly loaded."""
    user_mapping = get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        return None

    query = (
        db.query(models.FilmWebUserWatchlist)
        .options(
            joinedload(models.FilmWebUserWatchlist.media).selectinload(models.FilmWebMedia.tags)
        )
        .filter(models.FilmWebUserWatchlist.filmweb_id == user_mapping.filmweb_id)
    )
    if media_type is not None:
        query = query.join(models.FilmWebMedia).filter(models.FilmWebMedia.media_type == media_type)

    return query.all()


def get_user_watched_item(
    db: Session,
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    id_media: int | None = None,
) -> models.FilmWebUserWatched | None:
    user_mapping = get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        return None

    return (
        db.query(models.FilmWebUserWatched)
        .filter(
            models.FilmWebUserWatched.filmweb_id == user_mapping.filmweb_id,
            models.FilmWebUserWatched.id_media == id_media,
        )
        .first()
    )


def delete_user_watched_by_id(
    db: Session,
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    id_media: int | None = None,
) -> bool:
    user_mapping = get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        return False

    deleted = (
        db.query(models.FilmWebUserWatched)
        .filter(
            models.FilmWebUserWatched.filmweb_id == user_mapping.filmweb_id,
            models.FilmWebUserWatched.id_media == id_media,
        )
        .delete()
    )
    db.commit()
    return deleted > 0


def delete_user_watched_all(
    db: Session,
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    media_type: str | None = None,
) -> bool:
    user_mapping = get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        return False

    query = db.query(models.FilmWebUserWatched).filter(
        models.FilmWebUserWatched.filmweb_id == user_mapping.filmweb_id
    )
    if media_type is not None:
        media_ids = (
            db.query(models.FilmWebMedia.id)
            .filter(models.FilmWebMedia.media_type == media_type)
        )
        query = query.filter(models.FilmWebUserWatched.id_media.in_(media_ids))

    query.delete(synchronize_session=False)
    db.commit()
    return True


def get_watched_all(db: Session, media_type: str | None = None) -> list[models.FilmWebUserWatched]:
    query = db.query(models.FilmWebUserWatched)
    if media_type is not None:
        query = query.join(models.FilmWebMedia).filter(models.FilmWebMedia.media_type == media_type)
    return query.all()


#
# FILMWEB USER WATCHLIST
#


def upsert_user_watchlist(
    db: Session,
    item: schemas.FilmWebUserWatchlistCreate,
) -> models.FilmWebUserWatchlist:
    """Create or update a user watchlist item, creating base FilmWebMedia if missing."""
    _ensure_base_media(
        db,
        id_media=item.id_media,
        media_type=item.media_type,
        title=item.title,
        year=item.year,
        poster_url=item.poster_url,
    )

    db_item = (
        db.query(models.FilmWebUserWatchlist)
        .filter(
            models.FilmWebUserWatchlist.filmweb_id == item.filmweb_id,
            models.FilmWebUserWatchlist.id_media == item.id_media,
        )
        .first()
    )

    if db_item is None:
        db_item = models.FilmWebUserWatchlist(
            id_media=item.id_media,
            filmweb_id=item.filmweb_id,
            priority=item.priority,
            date=item.date,
        )
        db.add(db_item)
    else:
        db_item.priority = item.priority
        db_item.date = item.date

    db.commit()
    db.refresh(db_item)
    return db_item


def sync_user_watchlist(
    db: Session,
    filmweb_id: str,
    media_type: str,
    media_ids: list[int],
    items: list[dict] | None = None,
    allow_empty: bool = False,
) -> int | None:
    """Replace a user's watchlist for one media type, removing stale entries.

    An empty payload is treated as suspicious and never clears the stored list
    unless ``allow_empty`` is explicitly requested.
    """
    user_mapping = get_filmweb_user_mapping(db, None, filmweb_id, None)
    if user_mapping is None:
        return None

    normalized_type = "serial" if media_type in {"serial", "series"} else "film"
    item_by_id = {
        int(item["id_media"]): item
        for item in (items or [])
        if item.get("id_media") is not None
    }
    wanted_ids = {int(media_id) for media_id in media_ids} | set(item_by_id)
    if not wanted_ids and not allow_empty:
        return 0

    existing = (
        db.query(models.FilmWebUserWatchlist)
        .join(models.FilmWebMedia, models.FilmWebMedia.id == models.FilmWebUserWatchlist.id_media)
        .filter(
            models.FilmWebUserWatchlist.filmweb_id == user_mapping.filmweb_id,
            models.FilmWebMedia.media_type == normalized_type,
        )
        .all()
    )
    existing_by_id = {item.id_media: item for item in existing}

    for media_id, existing_item in existing_by_id.items():
        if media_id not in wanted_ids:
            db.delete(existing_item)

    for media_id in wanted_ids:
        metadata = item_by_id.get(media_id, {})
        _ensure_base_media(db, id_media=media_id, media_type=normalized_type)
        db_item = existing_by_id.get(media_id)
        if db_item is None:
            db_item = models.FilmWebUserWatchlist(
                id_media=media_id,
                filmweb_id=user_mapping.filmweb_id,
            )
            db.add(db_item)
        if metadata.get("priority") is not None:
            db_item.priority = metadata["priority"]
        if metadata.get("date") is not None:
            db_item.date = metadata["date"]

    db.commit()
    return len(wanted_ids)


def get_user_watchlist(
    db: Session,
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    media_type: str | None = None,
) -> list[models.FilmWebUserWatchlist] | None:
    user_mapping = get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        return None

    query = db.query(models.FilmWebUserWatchlist).filter(
        models.FilmWebUserWatchlist.filmweb_id == user_mapping.filmweb_id
    )
    if media_type is not None:
        query = query.join(models.FilmWebMedia).filter(models.FilmWebMedia.media_type == media_type)

    return query.all()


def delete_user_watchlist_item(
    db: Session,
    user_id: int | None = None,
    filmweb_id: str | None = None,
    discord_id: int | None = None,
    id_media: int | None = None,
) -> bool:
    user_mapping = get_filmweb_user_mapping(db, user_id, filmweb_id, discord_id)
    if user_mapping is None:
        return False

    deleted = (
        db.query(models.FilmWebUserWatchlist)
        .filter(
            models.FilmWebUserWatchlist.filmweb_id == user_mapping.filmweb_id,
            models.FilmWebUserWatchlist.id_media == id_media,
        )
        .delete()
    )
    db.commit()
    return deleted > 0


#
# TASKS
#


def create_task(db: Session, task: schemas.TaskCreate):
    existing_task = (
        db.query(models.Task)
        .filter(
            models.Task.task_type == task.task_type,
            models.Task.task_job == task.task_job,
            models.Task.task_status.in_([schemas.TaskStatus.QUEUED, schemas.TaskStatus.RUNNING]),
        )
        .first()
    )
    if existing_task is not None:
        return existing_task

    db_task = models.Task(**task.model_dump())
    db_task.task_created = datetime.now()

    db.add(db_task)
    db.commit()
    db.refresh(db_task)
    return db_task


def __change_task_status(db: Session, task_id: int, task_status: schemas.TaskStatus):
    db_task = db.query(models.Task).filter(models.Task.task_id == task_id).first()
    if db_task is None:
        return None

    db_task.task_status = task_status

    task_started = datetime.now() if task_status == schemas.TaskStatus.RUNNING else None
    if task_started is not None:
        db_task.task_started = task_started

    task_finished = datetime.now() if task_status == schemas.TaskStatus.COMPLETED else None
    if task_finished is not None:
        db_task.task_finished = task_finished

    db.commit()
    db.refresh(db_task)
    return db_task


def update_task_status(db: Session, task_id: int, task_status: schemas.TaskStatus):
    return __change_task_status(db, task_id, task_status)


def get_task_to_do(db: Session, task_types: schemas.TaskTypes, head: bool = False):
    # 0: new votes (notifications), 1: watched details refresh (one task per user and
    # media type at a time, so it never starves metadata scraping), 2: everything else.
    priority = case(
        (
            models.Task.task_type.in_(
                [
                    schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_MOVIES,
                    schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_SERIES,
                ]
            ),
            0,
        ),
        (
            models.Task.task_type.in_(
                [
                    schemas.TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES,
                    schemas.TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES,
                ]
            ),
            1,
        ),
        else_=2,
    )
    query = (
        db.query(models.Task)
        .filter(
            models.Task.task_status == schemas.TaskStatus.QUEUED,
            models.Task.task_type.in_(task_types),
        )
        .order_by(priority.asc(), models.Task.task_created.asc(), models.Task.task_id.asc())
    )

    dialect_name = db.get_bind().dialect.name
    if not head and dialect_name in {"mysql", "postgresql"}:
        query = query.with_for_update(skip_locked=True)

    task_to_do = query.first()
    if task_to_do is None or head:
        return task_to_do

    return __change_task_status(db, task_to_do.task_id, schemas.TaskStatus.RUNNING)


def remove_completed_tasks(db: Session):
    db.query(models.Task).filter(models.Task.task_status == schemas.TaskStatus.COMPLETED).delete()
    db.commit()


#
# MULTIPLE TASKS GENERATION
#

def _create_bulk_tasks(db: Session, task_type: schemas.TaskTypes, task_jobs: list[str]) -> bool:
    """Create queued tasks in bulk while skipping already queued or running duplicates."""
    if not task_jobs:
        return True

    active_jobs = {
        job
        for (job,) in db.query(models.Task.task_job)
        .filter(
            models.Task.task_type == task_type,
            models.Task.task_status.in_([schemas.TaskStatus.QUEUED, schemas.TaskStatus.RUNNING]),
        )
        .all()
    }

    now = datetime.now()
    new_tasks = []
    for job in task_jobs:
        if job in active_jobs:
            continue
        active_jobs.add(job)
        new_tasks.append(
            models.Task(
                task_status=schemas.TaskStatus.QUEUED,
                task_type=task_type,
                task_job=job,
                task_created=now,
            )
        )

    if new_tasks:
        db.add_all(new_tasks)
        db.commit()

    return True


def reset_tracked_media_metadata(db: Session) -> int:
    """One-off reset of metadata TTL for watched/watchlist titles and queue them."""
    media_ids = {
        media_id
        for (media_id,) in db.query(models.FilmWebUserWatched.id_media).distinct().all()
    } | {
        media_id
        for (media_id,) in db.query(models.FilmWebUserWatchlist.id_media).distinct().all()
    }
    if not media_ids:
        return 0

    media_items = (
        db.query(models.FilmWebMedia)
        .filter(models.FilmWebMedia.id.in_(media_ids))
        .all()
    )
    by_type: dict[str, list[int]] = {}
    for media in media_items:
        media.metadata_updated_at = None
        by_type.setdefault(media.media_type, []).append(media.id)
    db.commit()

    for media_type, ids in by_type.items():
        queue_metadata_for_media_ids(db, ids, media_type)
    return len(media_items)


def _get_media_requiring_metadata_refresh(db: Session, media_type: str):
    """Titles without metadata or past their TTL (see ``metadata_ttl``)."""
    now = datetime.now()
    media = models.FilmWebMedia
    first_new_year = metadata_ttl.first_new_release_year(now)
    new_release = or_(
        and_(media.year.is_(None), media.end_year.is_(None)),
        media.year >= first_new_year,
        media.end_year >= first_new_year,
    )
    return (
        db.query(media)
        .filter(
            media.media_type == media_type,
            or_(
                media.metadata_updated_at.is_(None),
                media.metadata_updated_at < now - metadata_ttl.OLDER_TITLE_TTL,
                and_(new_release, media.metadata_updated_at < now - metadata_ttl.NEW_RELEASE_TTL),
            ),
        )
        .all()
    )


# MOVIES


def create_scrap_filmweb_users_movies_task(db: Session) -> bool:
    filmweb_users = db.query(models.FilmWebUserMapping).all()
    return _create_bulk_tasks(
        db,
        schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_MOVIES,
        [str(user.filmweb_id) for user in filmweb_users],
    )


def create_scrap_filmweb_users_watchlist_movies_task(db: Session) -> bool:
    filmweb_users = db.query(models.FilmWebUserMapping).all()
    return _create_bulk_tasks(
        db,
        schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHLIST_MOVIES,
        [str(user.filmweb_id) for user in filmweb_users],
    )


def create_scrap_filmweb_movies_task(db: Session) -> bool:
    filmweb_movies = _get_media_requiring_metadata_refresh(db, "film")
    return _create_bulk_tasks(
        db,
        schemas.TaskTypes.SCRAP_FILMWEB_MOVIE,
        [str(movie.id) for movie in filmweb_movies],
    )


# SERIES


def create_scrap_filmweb_users_series_task(db: Session) -> bool:
    filmweb_users = db.query(models.FilmWebUserMapping).all()
    return _create_bulk_tasks(
        db,
        schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_SERIES,
        [str(user.filmweb_id) for user in filmweb_users],
    )


def create_scrap_filmweb_users_watchlist_series_task(db: Session) -> bool:
    filmweb_users = db.query(models.FilmWebUserMapping).all()
    return _create_bulk_tasks(
        db,
        schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHLIST_SERIES,
        [str(user.filmweb_id) for user in filmweb_users],
    )


def create_refresh_filmweb_users_movies_task(db: Session) -> bool:
    """Queue a silent refresh of existing watched movies for every mapped user."""
    filmweb_users = db.query(models.FilmWebUserMapping).all()
    return _create_bulk_tasks(
        db,
        schemas.TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES,
        [str(user.filmweb_id) for user in filmweb_users],
    )


def queue_watched_refresh_for_user(db: Session, filmweb_id: str, media_type: str = "film") -> bool:
    """Queue a silent refresh of one user's watched items (deduplicated)."""
    task_type = (
        schemas.TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES
        if media_type in {"serial", "series"}
        else schemas.TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES
    )
    return _create_bulk_tasks(db, task_type, [str(filmweb_id)])


def create_refresh_filmweb_users_series_task(db: Session) -> bool:
    """Queue a silent refresh of existing watched series for every mapped user."""
    filmweb_users = db.query(models.FilmWebUserMapping).all()
    return _create_bulk_tasks(
        db,
        schemas.TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES,
        [str(user.filmweb_id) for user in filmweb_users],
    )


_SYNC_TASK_TYPES = (
    schemas.TaskTypes.SYNC_FILMWEB_USER_WATCHED_MOVIES,
    schemas.TaskTypes.SYNC_FILMWEB_USER_WATCHED_SERIES,
)


def create_sync_filmweb_users_watched_task(db: Session, media_type: str = "film") -> bool:
    """Queue a full (authenticated) watched-history sync for every mapped user."""
    task_type = _SYNC_TASK_TYPES[1] if media_type in {"serial", "series"} else _SYNC_TASK_TYPES[0]
    filmweb_users = db.query(models.FilmWebUserMapping).all()
    return _create_bulk_tasks(db, task_type, [str(user.filmweb_id) for user in filmweb_users])


def queue_full_sync_for_user(db: Session, filmweb_id: str) -> bool:
    """Queue a full watched-history sync (movies and series) for one user."""
    if not filmweb_id:
        return False
    for task_type in _SYNC_TASK_TYPES:
        _create_bulk_tasks(db, task_type, [str(filmweb_id)])
    return True


def create_scrap_filmweb_series_task(db: Session) -> bool:
    filmweb_series = _get_media_requiring_metadata_refresh(db, "serial")
    return _create_bulk_tasks(
        db,
        schemas.TaskTypes.SCRAP_FILMWEB_SERIES,
        [str(series.id) for series in filmweb_series],
    )


#
# TASKS UPDATES/MGMT
#


def update_stuck_tasks(db: Session, minutes: int = 15):  # dodaj minuty
    stuck_tasks = (
        db.query(models.Task)
        .filter(models.Task.task_status == schemas.TaskStatus.RUNNING)
        .filter(models.Task.task_started < datetime.now() - timedelta(minutes=minutes))
        .all()
    )

    for task in stuck_tasks:
        task.task_status = schemas.TaskStatus.QUEUED
        task.task_started = None

    if stuck_tasks:
        db.commit()

    return True


def update_old_tasks(db: Session, minutes: int = 30):
    db.query(models.Task).filter(
        models.Task.task_created < datetime.now() - timedelta(minutes=minutes),
        models.Task.task_status.in_([schemas.TaskStatus.COMPLETED, schemas.TaskStatus.ERROR]),
    ).delete()
    db.commit()

    return True


def get_tasks_summary(db: Session, limit: int = 3) -> dict:
    """Return aggregated task statistics, queue health and ghost-task diagnostics."""
    now = datetime.now()

    status_counts: dict[str, int] = {}
    for status, count in (
        db.query(models.Task.task_status, func.count(models.Task.task_id))
        .group_by(models.Task.task_status)
        .all()
    ):
        if status is not None:
            status_counts[str(status)] = int(count)

    type_counts: dict[str, int] = {}
    for task_type, count in (
        db.query(models.Task.task_type, func.count(models.Task.task_id))
        .group_by(models.Task.task_type)
        .all()
    ):
        if task_type is not None:
            type_counts[str(task_type)] = int(count)

    for status in schemas.TaskStatus:
        status_counts.setdefault(status.value, 0)
    for task_type in schemas.TaskTypes:
        type_counts.setdefault(task_type.value, 0)

    running = (
        db.query(models.Task)
        .filter(models.Task.task_status == schemas.TaskStatus.RUNNING)
        .order_by(models.Task.task_created.asc(), models.Task.task_id.asc())
        .all()
    )
    queued = (
        db.query(models.Task)
        .filter(models.Task.task_status == schemas.TaskStatus.QUEUED)
        .order_by(models.Task.task_created.asc(), models.Task.task_id.asc())
        .all()
    )
    oldest = (
        db.query(models.Task)
        .order_by(models.Task.task_created.asc(), models.Task.task_id.asc())
        .limit(limit)
        .all()
    )
    newest = (
        db.query(models.Task)
        .order_by(models.Task.task_created.desc(), models.Task.task_id.desc())
        .limit(limit)
        .all()
    )

    active_tasks = running + queued
    scrap_task_types = {
        schemas.TaskTypes.SCRAP_FILMWEB_MOVIE.value,
        schemas.TaskTypes.SCRAP_FILMWEB_SERIES.value,
    }
    priority_task_types = {
        schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_MOVIES.value,
        schemas.TaskTypes.SCRAP_FILMWEB_USER_WATCHED_SERIES.value,
    }
    supported_task_types = scrap_task_types | priority_task_types | {
        schemas.TaskTypes.SEND_DISCORD_NOTIFICATION.value,
    }

    active_scrap_jobs = {
        str(task.task_job) for task in active_tasks if str(task.task_type) in scrap_task_types
    }
    active_notifications = [
        task
        for task in active_tasks
        if str(task.task_type) == schemas.TaskTypes.SEND_DISCORD_NOTIFICATION.value
    ]

    notification_media_ids: set[int] = set()
    parsed_notifications: list[tuple[models.Task, str, int]] = []
    for task in active_notifications:
        parts = str(task.task_job).split(",")
        if len(parts) != 3:
            continue
        _, media_type, media_id_raw = parts
        try:
            media_id = int(media_id_raw)
        except ValueError:
            continue
        notification_media_ids.add(media_id)
        parsed_notifications.append((task, media_type, media_id))

    media_by_id: dict[int, models.FilmWebMedia] = {}
    if notification_media_ids:
        media_by_id = {
            media.id: media
            for media in db.query(models.FilmWebMedia)
            .filter(models.FilmWebMedia.id.in_(notification_media_ids))
            .all()
        }

    orphan_notifications = 0
    orphan_notification_examples: list[dict] = []
    for task, media_type, media_id in parsed_notifications:
        media = media_by_id.get(media_id)
        if media is not None and media.metadata_updated_at is not None:
            continue
        if str(media_id) in active_scrap_jobs:
            continue
        orphan_notifications += 1
        if len(orphan_notification_examples) < 5:
            orphan_notification_examples.append(
                {
                    "task_id": task.task_id,
                    "media_id": media_id,
                    "media_type": media_type,
                }
            )

    unscraped_media_ids = [
        media_id
        for (media_id,) in db.query(models.FilmWebMedia.id)
        .filter(models.FilmWebMedia.metadata_updated_at.is_(None))
        .all()
    ]
    unscraped_media_without_task = sum(
        1 for media_id in unscraped_media_ids if str(media_id) not in active_scrap_jobs
    )
    unknown_or_legacy_tasks = sum(
        1 for task in active_tasks if str(task.task_type) not in supported_task_types
    )

    stuck_threshold = now - timedelta(minutes=15)
    stuck_running = [
        task
        for task in running
        if task.task_started is not None and task.task_started < stuck_threshold
    ]
    stuck_running_count = len(stuck_running)
    stuck_running_longest_seconds = (
        int(max((now - task.task_started).total_seconds() for task in stuck_running))
        if stuck_running
        else None
    )

    priority_queued = [task for task in queued if str(task.task_type) in priority_task_types]
    scrap_queued = [task for task in queued if str(task.task_type) in scrap_task_types]
    oldest_priority_created = min(
        (task.task_created for task in priority_queued if task.task_created is not None),
        default=None,
    )
    oldest_scrap_created = min(
        (task.task_created for task in scrap_queued if task.task_created is not None),
        default=None,
    )
    oldest_queued_priority_age_seconds = (
        int((now - oldest_priority_created).total_seconds()) if oldest_priority_created else None
    )
    oldest_queued_scrap_age_seconds = (
        int((now - oldest_scrap_created).total_seconds()) if oldest_scrap_created else None
    )

    completed_last_15m = (
        db.query(func.count(models.Task.task_id))
        .filter(
            models.Task.task_status == schemas.TaskStatus.COMPLETED,
            models.Task.task_finished >= now - timedelta(minutes=15),
        )
        .scalar()
        or 0
    )
    completed_last_60m = (
        db.query(func.count(models.Task.task_id))
        .filter(
            models.Task.task_status == schemas.TaskStatus.COMPLETED,
            models.Task.task_finished >= now - timedelta(minutes=60),
        )
        .scalar()
        or 0
    )

    if completed_last_15m > 0:
        tasks_per_minute = round(completed_last_15m / 15.0, 2)
    elif completed_last_60m > 0:
        tasks_per_minute = round(completed_last_60m / 60.0, 2)
    else:
        tasks_per_minute = 0.0

    queued_count = len(queued)
    eta_minutes = (
        round(queued_count / tasks_per_minute, 1)
        if queued_count > 0 and tasks_per_minute > 0
        else None
    )
    stalled = queued_count > 0 and len(running) == 0 and completed_last_15m == 0

    recent_errors = (
        db.query(models.Task)
        .filter(models.Task.task_status == schemas.TaskStatus.ERROR)
        .order_by(models.Task.task_created.desc(), models.Task.task_id.desc())
        .limit(3)
        .all()
    )

    return {
        "total": db.query(models.Task).count(),
        "by_status": status_counts,
        "by_type": type_counts,
        "running": running,
        "queued": queued,
        "oldest": oldest,
        "newest": newest,
        "ghost_tasks": {
            "orphan_notifications": orphan_notifications,
            "orphan_notification_examples": orphan_notification_examples,
            "unscraped_media_without_task": unscraped_media_without_task,
            "unknown_or_legacy_tasks": unknown_or_legacy_tasks,
        },
        "health": {
            "stuck_running_count": stuck_running_count,
            "stuck_running_longest_seconds": stuck_running_longest_seconds,
            "oldest_queued_priority_age_seconds": oldest_queued_priority_age_seconds,
            "oldest_queued_scrap_age_seconds": oldest_queued_scrap_age_seconds,
            "completed_last_15m": completed_last_15m,
            "completed_last_60m": completed_last_60m,
            "tasks_per_minute": tasks_per_minute,
            "eta_minutes": eta_minutes,
            "stalled": stalled,
            "recent_errors": recent_errors,
        },
    }

