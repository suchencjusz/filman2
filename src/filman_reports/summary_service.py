"""Analytical engine for N-user watched-together movie and series summaries.

The module reads the unified Filmweb schema (``filmweb_media`` /
``filmweb_user_watched`` / ``filmweb_user_watchlist``) through SQLAlchemy so it
works both on MariaDB 10.6 and SQLite.  Legacy databases (pre-unification
``filmweb_movies`` / ``filmweb_series`` tables) are still supported as a
read-only fallback to keep old command lines and tests working.
"""

from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

FILMWEB_POSTER_BASE = "https://fwcdn.pl/fpo/"
_POSTER_EXT_RE = re.compile(r"\.\$\.([a-zA-Z0-9]+)$")

TAG_GROUPS: dict[str, str] = {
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
TAG_GROUP_DEFAULTS = ("actors", "directors", "genres", "countries", "awards")


def build_poster_url(raw_url: str | None) -> str | None:
    """Normalize a Filmweb poster path or full URL to a working .8.webp URL."""
    if not raw_url or not str(raw_url).strip():
        return None
    cleaned = _POSTER_EXT_RE.sub(".8.webp", str(raw_url).strip())
    if cleaned.startswith(("http://", "https://")):
        return cleaned
    return f"{FILMWEB_POSTER_BASE}{cleaned.lstrip('/')}"


def _normalize_rate(value: Any) -> int | None:
    """Convert raw rating to int >= 1, treating <= 0 or None as unrated (None)."""
    if value is None:
        return None
    try:
        rate = int(value)
    except (TypeError, ValueError):
        return None
    return rate if rate >= 1 else None


def _normalize_float_rate(value: Any) -> float | None:
    """Convert raw community/critics rating to float > 0, or None."""
    if value is None:
        return None
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(rate) or rate <= 0:
        return None
    return round(rate, 2)


def _normalize_comment(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _as_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _media_kind(raw_type: Any) -> str:
    """Map database/export media type to the report vocabulary."""
    value = str(raw_type or "film").lower()
    if value in {"serial", "series", "tv", "show"}:
        return "series"
    return "movie"


def _tag_name(tag: Any) -> str | None:
    if isinstance(tag, str):
        return tag.strip() or None
    if isinstance(tag, dict):
        name = tag.get("name")
        if isinstance(name, dict):
            name = name.get("text")
        if name:
            return str(name).strip() or None
    return None


def _tag_type(tag: Any) -> str | None:
    if isinstance(tag, dict):
        value = tag.get("type")
        if value:
            return str(value).strip().lower()
        kind = tag.get("kind")
        if kind:
            return str(kind).strip().lower()
    return None


def _tag_external_id(tag: Any) -> int | None:
    if not isinstance(tag, dict):
        return None
    value = tag.get("external_id")
    if value is None:
        value = tag.get("id")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _group_tags(raw_tags: Any) -> dict[str, list[str]]:
    """Group arbitrary media tags into the report's stable tag buckets.

    Unknown tag types are preserved in ``tags["by_type"]`` so awards or other
    metadata collected by future crawler versions are not silently lost.
    """
    grouped: dict[str, list[str]] = {key: [] for key in TAG_GROUP_DEFAULTS}
    entities: dict[str, list[dict[str, Any]]] = {key: [] for key in TAG_GROUP_DEFAULTS}
    by_type: dict[str, list[str]] = {}

    if isinstance(raw_tags, dict):
        iterable: list[Any] = []
        for tag_type, values in raw_tags.items():
            if isinstance(values, (list, tuple, set)):
                for value in values:
                    iterable.append({"type": tag_type, "name": value})
            else:
                iterable.append({"type": tag_type, "name": values})
    elif isinstance(raw_tags, (list, tuple, set)):
        iterable = list(raw_tags)
    else:
        iterable = []

    for tag in iterable:
        name = _tag_name(tag)
        if not name:
            continue
        tag_type = _tag_type(tag) or ""
        bucket_type = tag_type or "other"
        by_type.setdefault(bucket_type, [])
        if name not in by_type[bucket_type]:
            by_type[bucket_type].append(name)

        bucket = TAG_GROUPS.get(tag_type, f"{tag_type}s" if tag_type else "")
        if bucket:
            grouped.setdefault(bucket, [])
            if name not in grouped[bucket]:
                grouped[bucket].append(name)
            entities.setdefault(bucket, [])
            entity = {"id": _tag_external_id(tag), "name": name}
            if entity not in entities[bucket]:
                entities[bucket].append(entity)

    grouped["by_type"] = by_type  # type: ignore[assignment]
    grouped["entities"] = entities  # type: ignore[assignment]
    return grouped


def _tags_from_model(media: Any) -> dict[str, list[str]]:
    raw_tags = []
    for tag in getattr(media, "tags", None) or []:
        raw_tags.append(
            {
                "type": getattr(tag, "type", None),
                "name": getattr(tag, "name", None),
                "external_id": getattr(tag, "external_id", None),
            }
        )
    return _group_tags(raw_tags)


def _default_tags(raw_tags: Any = None) -> dict[str, list[str]]:
    """Normalize either raw Filmweb tags or an already-grouped tag dictionary."""
    if isinstance(raw_tags, dict) and (
        "by_type" in raw_tags or any(key in raw_tags for key in TAG_GROUP_DEFAULTS)
    ):
        grouped = {key: list(raw_tags.get(key) or []) for key in TAG_GROUP_DEFAULTS}
        grouped["by_type"] = dict(raw_tags.get("by_type") or {})
        raw_entities = raw_tags.get("entities")
        entities: dict[str, list[dict[str, Any]]] = {}
        for key in TAG_GROUP_DEFAULTS:
            if isinstance(raw_entities, dict) and isinstance(raw_entities.get(key), list):
                entities[key] = [
                    {"id": _as_int(entry.get("id")), "name": str(entry.get("name"))}
                    for entry in raw_entities[key]
                    if isinstance(entry, dict) and entry.get("name")
                ]
            else:
                entities[key] = [{"id": None, "name": name} for name in grouped[key]]
        grouped["entities"] = entities  # type: ignore[assignment]
        for key, value in raw_tags.items():
            if key not in grouped and isinstance(value, (list, tuple)):
                grouped[key] = list(value)
        return grouped

    grouped = _group_tags(raw_tags) if raw_tags else {key: [] for key in TAG_GROUP_DEFAULTS}
    grouped.setdefault("by_type", {})
    grouped.setdefault("entities", {key: [] for key in TAG_GROUP_DEFAULTS})
    for key in TAG_GROUP_DEFAULTS:
        grouped.setdefault(key, [])
    return grouped


@dataclass(frozen=True)
class UserWatchEntry:
    """Single participant's watch record for a title."""

    rate: int | None = None
    watch_date: date | None = None
    comment: str | None = None
    favorite: bool = False
    seen_in_cinema: bool = False


@dataclass(frozen=True)
class WatchedItem:
    """Single title watched by all participants in a group."""

    media_id: int
    title: str
    media_type: str  # "movie" | "series"
    year: int | None
    watch_date: date | None
    by_user: dict[str, UserWatchEntry]
    genres: tuple[str, ...] = ()
    poster_url: str | None = None
    duration_minutes: int | None = None
    community_rate: float | None = None
    community_votes: int | None = None
    critics_rate: float | None = None
    original_title: str | None = None
    end_year: int | None = None
    episodes_count: int | None = None
    seasons_count: int | None = None
    tags: dict[str, list[str]] | None = None


@dataclass(frozen=True)
class WatchedPair:
    """Backward-compatible 2-user watched title dataclass."""

    media_id: int
    title: str
    media_type: str  # "movie" | "series"
    year: int | None
    watch_date: date | None
    rate_a: int | None
    rate_b: int | None
    genres: tuple[str, ...] = ()
    poster_url: str | None = None
    duration_minutes: int | None = None
    community_rate: float | None = None
    critics_rate: float | None = None
    comment_a: str | None = None
    comment_b: str | None = None
    favorite_a: bool = False
    favorite_b: bool = False


class WatchedPairsResult(list):
    """List of WatchedItem/WatchedPair with optional full-profile context attached."""

    def __init__(
        self,
        items: Iterable[WatchedItem | WatchedPair] = (),
        context: dict[str, Any] | None = None,
        participants: list[str] | None = None,
    ) -> None:
        super().__init__(items)
        self.context: dict[str, Any] | None = context
        self.participants: list[str] | None = participants


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(text[:19], fmt).date()
            except ValueError:
                continue
        try:
            return datetime.fromisoformat(text).date()
        except ValueError:
            return None
    return None



def _resolve_sqlite_path(db_url: str | None = None) -> Path:
    url = db_url or os.environ.get("SQLALCHEMY_DATABASE_URL", "sqlite:///filman.db")
    if url.startswith("sqlite:///"):
        return Path(url[len("sqlite:///") :])
    if url.startswith("sqlite://"):
        return Path(url[len("sqlite://") :])
    parsed = urlparse(url)
    if parsed.scheme and parsed.scheme != "sqlite":
        raise ValueError(f"Unsupported database scheme for direct CLI reader: {parsed.scheme}")
    return Path(url)



def _create_engine(db_url: str | None = None):
    from sqlalchemy import create_engine

    url = db_url or os.environ.get("SQLALCHEMY_DATABASE_URL", "sqlite:///filman.db")
    if url.startswith("sqlite") and ":memory:" not in url:
        db_path = _resolve_sqlite_path(url)
        if not db_path.exists():
            raise FileNotFoundError(f"Database file not found: {db_path}")
    return create_engine(url, pool_pre_ping=True)


def _model_to_normalized(media: Any, watched: Any = None, watchlist: Any = None) -> dict[str, Any]:
    """Convert a FilmWebMedia ORM row plus optional user row to a normalized dict."""
    media_type = _media_kind(getattr(media, "media_type", "film"))
    tags = _tags_from_model(media)
    item: dict[str, Any] = {
        "id": int(getattr(media, "id")),
        "title": getattr(media, "title", None) or "(brak tytułu)",
        "type": media_type,
        "year": _as_int(getattr(media, "year", None)),
        "end_year": _as_int(getattr(media, "end_year", None)),
        "original_title": getattr(media, "original_title", None),
        "international_title": getattr(media, "international_title", None),
        "poster_url": build_poster_url(getattr(media, "poster_url", None)),
        "cover_url": build_poster_url(getattr(media, "cover_url", None)),
        "community_rate": _normalize_float_rate(getattr(media, "community_rate", None)),
        "community_votes": _as_int(getattr(media, "community_votes", None)),
        "critics_rate": _normalize_float_rate(getattr(media, "critics_rate", None)),
        "critics_votes": _as_int(getattr(media, "critics_votes", None)),
        "duration_minutes": _as_int(getattr(media, "duration", None)),
        "episodes_count": _as_int(getattr(media, "episodes_count", None)),
        "seasons_count": _as_int(getattr(media, "seasons_count", None)),
        "tags": tags,
    }
    if watched is not None:
        item.update(
            {
                "watch_date": _parse_date(getattr(watched, "date", None)),
                "rate": _normalize_rate(getattr(watched, "rate", None)),
                "comment": _normalize_comment(getattr(watched, "comment", None)),
                "favorite": bool(getattr(watched, "favorite", False)),
                "seen_in_cinema": bool(getattr(watched, "seen_in_cinema", False)),
            }
        )
    if watchlist is not None:
        item.update(
            {
                "priority": _as_int(getattr(watchlist, "priority", None)),
                "watchlist_date": _parse_date(getattr(watchlist, "date", None)),
            }
        )
    return item



def _fetch_new_user_items(session: Any, filmweb_id: str) -> list[dict[str, Any]]:
    from sqlalchemy.orm import selectinload

    from filman_server.database import models

    rows = (
        session.query(models.FilmWebUserWatched)
        .filter(models.FilmWebUserWatched.filmweb_id == filmweb_id)
        .options(selectinload(models.FilmWebUserWatched.media).selectinload(models.FilmWebMedia.tags))
        .all()
    )
    return [
        _model_to_normalized(row.media, watched=row)
        for row in rows
        if getattr(row, "media", None) is not None
    ]


def _fetch_new_user_watchlist(session: Any, filmweb_id: str) -> list[dict[str, Any]]:
    from sqlalchemy.orm import selectinload

    from filman_server.database import models

    rows = (
        session.query(models.FilmWebUserWatchlist)
        .filter(models.FilmWebUserWatchlist.filmweb_id == filmweb_id)
        .options(selectinload(models.FilmWebUserWatchlist.media).selectinload(models.FilmWebMedia.tags))
        .all()
    )
    return [
        _model_to_normalized(row.media, watchlist=row)
        for row in rows
        if getattr(row, "media", None) is not None
    ]


def _fetch_legacy_user_items(conn: Any, media_table: str, watched_table: str, media_type: str, filmweb_id: str):
    from sqlalchemy import MetaData, Table, bindparam, select

    metadata = MetaData()
    media = Table(media_table, metadata, autoload_with=conn)
    watched = Table(watched_table, metadata, autoload_with=conn)
    stmt = (
        select(
            media.c.id.label("media_id"),
            media.c.title.label("title"),
            media.c.year.label("year"),
            media.c.poster_url.label("poster_url"),
            media.c.community_rate.label("community_rate"),
            media.c.critics_rate.label("critics_rate"),
            watched.c.date.label("watch_date"),
            watched.c.rate.label("rate"),
            watched.c.comment.label("comment"),
            watched.c.favorite.label("favorite"),
        )
        .select_from(watched.join(media, media.c.id == watched.c.id_media))
        .where(watched.c.filmweb_id == bindparam("filmweb_id"))
    )
    rows = conn.execute(stmt, {"filmweb_id": filmweb_id}).mappings().all()
    items: list[dict[str, Any]] = []
    for row in rows:
        items.append(
            {
                "id": int(row["media_id"]),
                "title": row["title"] or "(brak tytułu)",
                "type": media_type,
                "year": _as_int(row["year"]),
                "end_year": None,
                "original_title": None,
                "poster_url": build_poster_url(row["poster_url"]),
                "community_rate": _normalize_float_rate(row["community_rate"]),
                "critics_rate": _normalize_float_rate(row["critics_rate"]),
                "duration_minutes": None,
                "episodes_count": None,
                "seasons_count": None,
                "tags": _default_tags(),
                "watch_date": _parse_date(row["watch_date"]),
                "rate": _normalize_rate(row["rate"]),
                "comment": _normalize_comment(row["comment"]),
                "favorite": bool(row["favorite"]),
                "seen_in_cinema": False,
            }
        )
    return items



def list_people(db_url: str | None = None) -> list[dict[str, Any]]:
    """Return available Filmweb users from the database with watched counts."""
    from sqlalchemy import inspect, text

    resolved_url = db_url or os.environ.get("SQLALCHEMY_DATABASE_URL", "sqlite:///filman.db")
    if str(resolved_url).startswith("sqlite"):
        db_path = _resolve_sqlite_path(resolved_url)
        if not db_path.exists():
            return []

    engine = _create_engine(db_url)
    try:
        tables = set(inspect(engine).get_table_names())
        with engine.connect() as conn:
            if {"filmweb_media", "filmweb_user_watched"}.issubset(tables):
                rows = conn.execute(
                    text(
                        """
                        SELECT m.filmweb_id,
                               m.user_id,
                               COALESCE(SUM(CASE WHEN fm.media_type = 'film' THEN 1 ELSE 0 END), 0) AS movies_count,
                               COALESCE(SUM(CASE WHEN fm.media_type = 'serial' THEN 1 ELSE 0 END), 0) AS series_count
                        FROM filmweb_user_mapping m
                        LEFT JOIN filmweb_user_watched w ON w.filmweb_id = m.filmweb_id
                        LEFT JOIN filmweb_media fm ON fm.id = w.id_media
                        GROUP BY m.id, m.filmweb_id, m.user_id
                        ORDER BY m.id ASC
                        """
                    )
                ).fetchall()
            else:
                rows = conn.execute(
                    text(
                        """
                        SELECT m.filmweb_id,
                               m.user_id,
                               COALESCE((SELECT COUNT(*) FROM filmweb_user_watched_movies wm WHERE wm.filmweb_id = m.filmweb_id), 0) AS movies_count,
                               COALESCE((SELECT COUNT(*) FROM filmweb_user_watched_series ws WHERE ws.filmweb_id = m.filmweb_id), 0) AS series_count
                        FROM filmweb_user_mapping m
                        ORDER BY m.id ASC
                        """
                    )
                ).fetchall()
        return [
            {
                "filmweb_id": r._mapping["filmweb_id"],
                "user_id": r._mapping["user_id"],
                "movies_count": int(r._mapping["movies_count"]),
                "series_count": int(r._mapping["series_count"]),
            }
            for r in rows
        ]
    finally:
        engine.dispose()


def load_watched_group(users: list[str], db_url: str | None = None) -> WatchedPairsResult:
    """Load all movies and series watched by every user in `users`, plus profile context."""
    dedup_users = list(dict.fromkeys(u.strip() for u in users if u and u.strip()))
    if len(dedup_users) < 2:
        raise ValueError("At least 2 distinct participants are required.")

    from sqlalchemy import inspect

    engine = _create_engine(db_url)
    try:
        tables = set(inspect(engine).get_table_names())
        items_by_user: dict[str, list[dict[str, Any]]] = {}
        watchlist_by_user: dict[str, list[dict[str, Any]]] = {}

        if {"filmweb_media", "filmweb_user_watched"}.issubset(tables):
            from sqlalchemy.orm import sessionmaker

            Session = sessionmaker(bind=engine)
            with Session() as session:
                for u in dedup_users:
                    items_by_user[u] = _fetch_new_user_items(session, u)
                    watchlist_by_user[u] = _fetch_new_user_watchlist(session, u)
        else:
            with engine.connect() as conn:
                for u in dedup_users:
                    items_by_user[u] = _fetch_legacy_user_items(
                        conn, "filmweb_movies", "filmweb_user_watched_movies", "movie", u
                    ) + _fetch_legacy_user_items(
                        conn, "filmweb_series", "filmweb_user_watched_series", "series", u
                    )
                    watchlist_by_user[u] = []

        shared_items = _intersect_group_items(dedup_users, items_by_user)
        context = _build_group_context(dedup_users, items_by_user, watchlist_by_user)
        return WatchedPairsResult(shared_items, context=context, participants=dedup_users)
    finally:
        engine.dispose()



def _export_items_to_normalized(export_payload: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key, media_type in (("movies", "movie"), ("series", "series")):
        for item in export_payload.get(key, []) or []:
            if not isinstance(item, dict) or item.get("id") is None:
                continue
            tags = _default_tags(item.get("tags") or [])
            items.append(
                {
                    "id": int(item["id"]),
                    "title": item.get("title") or "(brak tytułu)",
                    "type": _media_kind(item.get("media_type") or media_type),
                    "year": _as_int(item.get("year")),
                    "end_year": _as_int(item.get("other_year") if item.get("other_year") is not None else item.get("end_year")),
                    "original_title": item.get("original_title"),
                    "poster_url": build_poster_url(item.get("poster_url")),
                    "community_rate": _normalize_float_rate(item.get("community_rate")),
                    "community_votes": _as_int(item.get("community_votes")),
                    "critics_rate": _normalize_float_rate(item.get("critics_rate")),
                    "duration_minutes": _as_int(
                        item.get("duration") if item.get("duration") is not None else item.get("duration_minutes")
                    ),
                    "episodes_count": _as_int(item.get("episodes_count")),
                    "seasons_count": _as_int(item.get("seasons_count")),
                    "tags": tags,
                    "watch_date": _parse_date(item.get("date_watched") or item.get("watch_date")),
                    "rate": _normalize_rate(item.get("user_rate") if item.get("user_rate") is not None else item.get("rate")),
                    "comment": _normalize_comment(item.get("user_comment") or item.get("comment")),
                    "favorite": bool(item.get("favorite", False)),
                    "seen_in_cinema": bool(item.get("seen_in_cinema", False)),
                }
            )
    return items


def _export_watchlist_to_normalized(export_payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw = export_payload.get("watchlist") or []
    if isinstance(raw, dict):
        raw = raw.get("items") or raw.get("watchlist") or []
    items: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        items.append(
            {
                "id": int(item["id"]),
                "title": item.get("title") or "(brak tytułu)",
                "type": _media_kind(item.get("media_type") or item.get("type")),
                "year": _as_int(item.get("year")),
                "end_year": _as_int(item.get("other_year") if item.get("other_year") is not None else item.get("end_year")),
                "original_title": item.get("original_title"),
                "poster_url": build_poster_url(item.get("poster_url")),
                "community_rate": _normalize_float_rate(item.get("community_rate")),
                "community_votes": _as_int(item.get("community_votes")),
                "critics_rate": _normalize_float_rate(item.get("critics_rate")),
                "duration_minutes": _as_int(item.get("duration")),
                "tags": _default_tags(item.get("tags") or []),
                "priority": _as_int(item.get("priority")),
                "watchlist_date": _parse_date(item.get("date") or item.get("date_added")),
            }
        )
    return items


def _item_average_rate(item: dict[str, Any], users: list[str] | None = None) -> float | None:
    if users:
        rates = [_normalize_rate(item.get("by_user", {}).get(u, {}).get("rate")) for u in users]
        if any(rate is None for rate in rates):
            return None
        return round(_mean([float(r) for r in rates]), 2)  # type: ignore[arg-type]
    rate = _normalize_rate(item.get("rate"))
    return float(rate) if rate is not None else None



def _build_group_context(
    users: list[str],
    items_by_user: dict[str, list[dict[str, Any]]],
    watchlist_by_user: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Compute per-participant profile totals, solo vs shared ratings, and recommendations."""
    keys_by_user = {u: {(it["type"], it["id"]) for it in items_by_user.get(u, [])} for u in users}
    shared_keys = set.intersection(*(keys_by_user[u] for u in users)) if users else set()

    profiles: dict[str, dict[str, Any]] = {}
    for u in users:
        items = items_by_user.get(u, [])
        solo_items = [it for it in items if (it["type"], it["id"]) not in shared_keys]
        movies_count = sum(1 for it in items if it["type"] == "movie")
        series_count = sum(1 for it in items if it["type"] == "series")
        total = len(items)
        coverage = round((len(shared_keys) / total) * 100.0, 1) if total > 0 else 0.0

        all_rates = [float(it["rate"]) for it in items if it.get("rate") is not None]
        solo_rates = [float(it["rate"]) for it in solo_items if it.get("rate") is not None]
        together_rates = [
            float(it["rate"])
            for it in items
            if it.get("rate") is not None and (it["type"], it["id"]) in shared_keys
        ]
        favorites_count = sum(1 for it in items if it.get("favorite"))
        cinema_count = sum(1 for it in items if it.get("seen_in_cinema"))
        profiles[u] = {
            "total_count": total,
            "movies_count": movies_count,
            "series_count": series_count,
            "shared_count": len(shared_keys),
            "coverage_pct": coverage,
            "mean_all": round(_mean(all_rates), 2) if all_rates else None,
            "mean_solo": round(_mean(solo_rates), 2) if solo_rates else None,
            "mean_together": round(_mean(together_rates), 2) if together_rates else None,
            "solo_rated_count": len(solo_rates),
            "favorites_count": favorites_count,
            "cinema_count": cinema_count,
            "watchlist_count": len((watchlist_by_user or {}).get(u, [])),
        }


    # Recommendations per user: titles the target has not seen yet that the
    # remaining active participants watched and rated highly.  Candidates are
    # ranked by the group's average rating first and by the number of people
    # recommending the title second.
    recommendations: dict[str, list[dict[str, Any]]] = {}
    for target_user in users:
        seen_by_target = keys_by_user[target_user]
        candidates_map: dict[tuple[str, int], dict[str, Any]] = {}
        for other_user in users:
            if other_user == target_user:
                continue
            for it in items_by_user.get(other_user, []):
                key = (it["type"], it["id"])
                if key in seen_by_target:
                    continue
                rate = _normalize_rate(it.get("rate"))
                favorite = bool(it.get("favorite"))
                if rate is None and not favorite:
                    continue
                if key not in candidates_map:
                    candidates_map[key] = {
                        "id": it["id"],
                        "title": it["title"],
                        "type": it["type"],
                        "year": it["year"],
                        "poster_url": it["poster_url"],
                        "community_rate": it["community_rate"],
                        "critics_rate": it["critics_rate"],
                        "duration_minutes": it.get("duration_minutes"),
                        "rate": rate,
                        "favorite": favorite,
                        "recommended_by": [],
                        "ratings": {},
                    }
                existing = candidates_map[key]
                existing["recommended_by"].append(other_user)
                existing["ratings"][other_user] = rate
                if favorite:
                    existing["favorite"] = True
                if rate is not None and (existing["rate"] is None or rate > existing["rate"]):
                    existing["rate"] = rate

        rec_list: list[dict[str, Any]] = []
        for entry in candidates_map.values():
            valid_rates = [float(rate) for rate in entry["ratings"].values() if rate is not None]
            entry["group_avg"] = round(_mean(valid_rates), 2) if valid_rates else None
            entry["recommend_count"] = len(entry["recommended_by"])
            is_worth_watching = (
                entry["favorite"]
                or (entry["group_avg"] is not None and entry["group_avg"] >= 6.5)
            )
            if is_worth_watching:
                rec_list.append(entry)

        rec_list.sort(
            key=lambda it: (
                -(it["group_avg"] or 0.0),
                -it["recommend_count"],
                0 if it["favorite"] else 1,
                -(it["rate"] or 0),
                it["title"],
            )
        )
        recommendations[target_user] = rec_list[:6]

    return {
        "profiles": profiles,
        "recommendations": recommendations,
        "items_by_user": items_by_user,
        "watchlist_by_user": watchlist_by_user or {},
    }



def _intersect_group_items(
    users: list[str],
    items_by_user: dict[str, list[dict[str, Any]]],
) -> list[WatchedItem]:
    """Compute intersection of watched titles across all users."""
    indexed: dict[str, dict[tuple[str, int], dict[str, Any]]] = {
        u: {(it["type"], it["id"]): it for it in items_by_user.get(u, [])}
        for u in users
    }
    if not users:
        return []
    shared_keys = set.intersection(*(set(indexed[u].keys()) for u in users))

    result: list[WatchedItem] = []
    for key in sorted(shared_keys):
        media_type, media_id = key
        records = [indexed[u][key] for u in users]

        title = next((r["title"] for r in records if r.get("title")), "(brak tytułu)")
        year = next((r["year"] for r in records if r.get("year") is not None), None)
        poster_url = next((r["poster_url"] for r in records if r.get("poster_url")), None)
        comm_rate = next((r["community_rate"] for r in records if r.get("community_rate") is not None), None)
        comm_votes = next((r.get("community_votes") for r in records if r.get("community_votes") is not None), None)
        crit_rate = next((r["critics_rate"] for r in records if r.get("critics_rate") is not None), None)
        duration = next((r.get("duration_minutes") for r in records if r.get("duration_minutes") is not None), None)
        end_year = next((r.get("end_year") for r in records if r.get("end_year") is not None), None)
        original_title = next((r.get("original_title") for r in records if r.get("original_title")), None)
        episodes_count = next((r.get("episodes_count") for r in records if r.get("episodes_count") is not None), None)
        seasons_count = next((r.get("seasons_count") for r in records if r.get("seasons_count") is not None), None)
        tags = next((r.get("tags") for r in records if r.get("tags")), None)
        genres = tuple((tags or {}).get("genres") or ())

        by_user: dict[str, UserWatchEntry] = {}
        dates: list[date] = []
        for u, rec in zip(users, records):
            wd = rec.get("watch_date")
            if wd is not None:
                dates.append(wd)
            by_user[u] = UserWatchEntry(
                rate=rec.get("rate"),
                watch_date=wd,
                comment=rec.get("comment"),
                favorite=bool(rec.get("favorite", False)),
                seen_in_cinema=bool(rec.get("seen_in_cinema", False)),
            )

        watch_date = max(dates) if dates else None
        result.append(
            WatchedItem(
                media_id=int(media_id),
                title=title,
                media_type=media_type,
                year=year,
                watch_date=watch_date,
                by_user=by_user,
                genres=genres,
                poster_url=poster_url,
                duration_minutes=duration,
                community_rate=comm_rate,
                community_votes=_as_int(comm_votes),
                critics_rate=crit_rate,
                original_title=original_title,
                end_year=end_year,
                episodes_count=episodes_count,
                seasons_count=seasons_count,
                tags=tags,
            )
        )
    return result


def group_from_exports(exports: dict[str, dict[str, Any]]) -> WatchedPairsResult:
    """Build WatchedPairsResult from a mapping of {nick: export_json} for N >= 2 users."""
    users = list(exports.keys())
    if len(users) < 2:
        raise ValueError("At least 2 participants are required.")
    items_by_user = {u: _export_items_to_normalized(exports[u]) for u in users}
    watchlist_by_user = {u: _export_watchlist_to_normalized(exports[u]) for u in users}
    shared_items = _intersect_group_items(users, items_by_user)
    context = _build_group_context(users, items_by_user, watchlist_by_user)
    return WatchedPairsResult(shared_items, context=context, participants=users)


def pairs_from_exports(
    export_a: dict[str, Any],
    export_b: dict[str, Any],
    person_a: str = "Osoba A",
    person_b: str = "Osoba B",
) -> WatchedPairsResult:
    """Build WatchedPairsResult from two /filmweb/user/watched/export JSON payloads."""
    return group_from_exports({person_a: export_a, person_b: export_b})


def load_watched_pairs(
    person_a: str | None = None,
    person_b: str | None = None,
    db_url: str | None = None,
    users: list[str] | None = None,
) -> WatchedPairsResult:
    """Load watched titles for 2 or more users (backward compatible with person_a, person_b)."""
    if users is not None:
        return load_watched_group(users, db_url=db_url)
    if not person_a or not person_b:
        raise ValueError("Both person_a and person_b (or users list) must be provided.")
    return load_watched_group([person_a, person_b], db_url=db_url)



def filter_pairs(
    pairs: Iterable[WatchedItem | WatchedPair],
    period: str = "last_year",
    date_from: str | date | datetime | None = None,
    date_to: str | date | datetime | None = None,
    reference_date: date | None = None,
) -> tuple[list[Any], date | None, date | None]:
    """Filter items by period ('last_year' | 'all') or explicit date_from/date_to.

    Records with watch_date == None are skipped whenever time filtering is active.
    """
    ref = reference_date or date.today()
    start = _parse_date(date_from)
    end = _parse_date(date_to)

    if start is None and end is None:
        if period == "last_year":
            start = ref - timedelta(days=365)
            end = ref
        elif period == "all":
            pass
        else:
            raise ValueError(f"Unsupported period: {period!r}. Expected 'last_year' or 'all'.")

    filtering_active = start is not None or end is not None
    filtered: list[Any] = []
    for p in pairs:
        if p.watch_date is None:
            if filtering_active:
                continue
            filtered.append(p)
            continue
        if start is not None and p.watch_date < start:
            continue
        if end is not None and p.watch_date > end:
            continue
        filtered.append(p)

    return filtered, start, end


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    m = _mean(values)
    variance = sum((v - m) ** 2 for v in values) / len(values)
    return math.sqrt(variance)


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mx = _mean(xs)
    my = _mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mx) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - my) ** 2 for y in ys))
    if den_x == 0.0 or den_y == 0.0:
        return None
    return round(num / (den_x * den_y), 4)


def _agreement_pct_from_spreads(spreads: list[int | float]) -> float:
    if not spreads:
        return 0.0
    scores = [max(0.0, 1.0 - float(s) / 9.0) * 100.0 for s in spreads]
    return round(_mean(scores), 1)


def _item_tags(item: WatchedItem | dict[str, Any], bucket: str) -> list[str]:
    if isinstance(item, WatchedItem):
        tags = item.tags or {}
        if not tags and item.genres:
            if bucket == "genres":
                return list(item.genres)
        return [str(name) for name in tags.get(bucket, []) if name]
    tags = item.get("tags") or {}
    return [str(name) for name in tags.get(bucket, []) if name]


def _item_tag_entities(item: WatchedItem | dict[str, Any], bucket: str) -> list[dict[str, Any]]:
    tags = item.tags if isinstance(item, WatchedItem) else item.get("tags")
    if not isinstance(tags, dict):
        return [{"id": None, "name": name} for name in _item_tags(item, bucket)]
    entities = tags.get("entities")
    if isinstance(entities, dict) and isinstance(entities.get(bucket), list):
        result = [
            {"id": _as_int(entry.get("id")), "name": str(entry.get("name"))}
            for entry in entities[bucket]
            if isinstance(entry, dict) and entry.get("name")
        ]
        if result:
            return result
    return [{"id": None, "name": name} for name in _item_tags(item, bucket)]


def _coerce_item(item: WatchedItem | WatchedPair, users: list[str]) -> WatchedItem:
    if isinstance(item, WatchedItem):
        # Remap default placeholders ("Osoba A", "Osoba B") if caller supplied explicit names
        if (
            len(users) == 2
            and set(item.by_user.keys()) == {"Osoba A", "Osoba B"}
            and set(users) != {"Osoba A", "Osoba B"}
        ):
            remapped = {
                users[0]: item.by_user["Osoba A"],
                users[1]: item.by_user["Osoba B"],
            }
            return WatchedItem(
                media_id=item.media_id,
                title=item.title,
                media_type=item.media_type,
                year=item.year,
                watch_date=item.watch_date,
                by_user=remapped,
                genres=item.genres,
                poster_url=item.poster_url,
                duration_minutes=item.duration_minutes,
                community_rate=item.community_rate,
                community_votes=item.community_votes,
                critics_rate=item.critics_rate,
                original_title=item.original_title,
                end_year=item.end_year,
                episodes_count=item.episodes_count,
                seasons_count=item.seasons_count,
                tags=item.tags,
            )
        return item

    # Convert legacy WatchedPair
    u_a = users[0]
    u_b = users[1]
    by_user = {
        u_a: UserWatchEntry(
            rate=_normalize_rate(item.rate_a),
            watch_date=item.watch_date,
            comment=_normalize_comment(item.comment_a),
            favorite=bool(item.favorite_a),
        ),
        u_b: UserWatchEntry(
            rate=_normalize_rate(item.rate_b),
            watch_date=item.watch_date,
            comment=_normalize_comment(item.comment_b),
            favorite=bool(item.favorite_b),
        ),
    }
    return WatchedItem(
        media_id=item.media_id,
        title=item.title,
        media_type=item.media_type,
        year=item.year,
        watch_date=item.watch_date,
        by_user=by_user,
        genres=item.genres,
        poster_url=build_poster_url(item.poster_url),
        duration_minutes=item.duration_minutes,
        community_rate=_normalize_float_rate(item.community_rate),
        critics_rate=_normalize_float_rate(item.critics_rate),
        tags=_default_tags([{"type": "genre", "name": g} for g in item.genres]),
    )



def _item_to_dict(item: WatchedItem, users: list[str]) -> dict[str, Any]:
    by_user_out: dict[str, dict[str, Any]] = {}
    rates: list[int] = []
    dates: list[date] = []
    all_rated = True

    for u in users:
        entry = item.by_user.get(u, UserWatchEntry())
        rate = _normalize_rate(entry.rate)
        if rate is None:
            all_rated = False
        else:
            rates.append(rate)
        wd = entry.watch_date or item.watch_date
        if wd is not None:
            dates.append(wd)
        by_user_out[u] = {
            "rate": rate,
            "date": wd.isoformat() if wd else None,
            "comment": _normalize_comment(entry.comment),
            "favorite": bool(entry.favorite),
            "seen_in_cinema": bool(entry.seen_in_cinema),
        }

    avg_rate = round(_mean([float(r) for r in rates]), 2) if (all_rated and rates) else None
    spread = (max(rates) - min(rates)) if (all_rated and len(rates) >= 2) else None
    if len(dates) >= 2:
        max_days_diff: int | None = (max(dates) - min(dates)).days
    elif len(dates) == 1:
        max_days_diff = 0
    else:
        max_days_diff = None

    tags = _default_tags(item.tags)
    if item.genres and not tags.get("genres"):
        tags["genres"] = list(item.genres)

    return {
        "id": item.media_id,
        "title": item.title,
        "type": item.media_type,
        "year": item.year,
        "end_year": item.end_year,
        "original_title": item.original_title,
        "date": item.watch_date.isoformat() if item.watch_date else None,
        "poster_url": build_poster_url(item.poster_url),
        "duration_minutes": item.duration_minutes,
        "episodes_count": item.episodes_count,
        "seasons_count": item.seasons_count,
        "community_rate": _normalize_float_rate(item.community_rate),
        "community_votes": _as_int(getattr(item, "community_votes", None)),
        "critics_rate": _normalize_float_rate(item.critics_rate),
        "tags": tags,
        "avg_rate": avg_rate,
        "spread": spread,
        "max_days_diff": max_days_diff,
        "by_user": by_user_out,
    }


def _compute_crowd_group(items: list[WatchedItem], users: list[str]) -> dict[str, Any]:
    """Compute per-user vs community_rate and critics_rate for a subset of rated items."""
    comm = [it.community_rate for it in items if it.community_rate is not None and it.community_rate > 0]
    crit = [it.critics_rate for it in items if it.critics_rate is not None and it.critics_rate > 0]
    mean_comm = round(_mean(comm), 2) if comm else None
    mean_crit = round(_mean(crit), 2) if crit else None

    by_user: dict[str, dict[str, Any]] = {}
    for u in users:
        u_rates = [
            float(it.by_user[u].rate)  # type: ignore[arg-type]
            for it in items
            if u in it.by_user and _normalize_rate(it.by_user[u].rate) is not None
        ]
        mean_u = round(_mean(u_rates), 2) if u_rates else None
        deviations = [
            abs(float(it.by_user[u].rate) - float(it.community_rate))
            for it in items
            if u in it.by_user
            and _normalize_rate(it.by_user[u].rate) is not None
            and it.community_rate is not None
            and it.community_rate > 0
        ]
        by_user[u] = {
            "mean": mean_u,
            "vs_community": round(mean_u - mean_comm, 2) if (mean_u is not None and mean_comm is not None) else None,
            "vs_critics": round(mean_u - mean_crit, 2) if (mean_u is not None and mean_crit is not None) else None,
            "mad_vs_community": round(_mean(deviations), 2) if deviations else None,
        }

    return {
        "count": len(items),
        "by_user": by_user,
        "mean_community": mean_comm,
        "mean_critics": mean_crit,
    }


def _compute_age_buckets(items: list[WatchedItem], users: list[str]) -> list[dict[str, Any]]:
    """Classify watched titles into 4 release-to-watch age buckets (Świeżynki vs Wykopaliska)."""
    bucket_defs = [
        ("0–1 lat", lambda age: age <= 1),
        ("2–5 lat", lambda age: 2 <= age <= 5),
        ("6–15 lat", lambda age: 6 <= age <= 15),
        ("16+ lat", lambda age: age >= 16),
    ]
    acc: dict[str, list[WatchedItem]] = {lbl: [] for lbl, _ in bucket_defs}
    for it in items:
        if it.watch_date is None or it.year is None:
            continue
        age = max(0, it.watch_date.year - it.year)
        for lbl, pred in bucket_defs:
            if pred(age):
                acc[lbl].append(it)
                break

    out: list[dict[str, Any]] = []
    for lbl, _ in bucket_defs:
        bucket_items = acc[lbl]
        rates: list[float] = []
        for it in bucket_items:
            u_rates = [it.by_user[u].rate for u in users if u in it.by_user and it.by_user[u].rate is not None]
            if len(u_rates) == len(users):
                rates.append(_mean([float(r) for r in u_rates]))  # type: ignore[arg-type]
        out.append(
            {
                "label": lbl,
                "count": len(bucket_items),
                "avg_rate": round(_mean(rates), 2) if rates else None,
            }
        )
    return out



def _compute_chapters(dated_items: list[WatchedItem], users: list[str], gap_days: int = 60) -> list[dict[str, Any]]:
    """Split chronological watch history into chapters whenever gap > 60 days."""
    if not dated_items:
        return []

    groups: list[list[WatchedItem]] = [[dated_items[0]]]
    for it in dated_items[1:]:
        prev_date = groups[-1][-1].watch_date
        cur_date = it.watch_date
        if prev_date is not None and cur_date is not None and (cur_date - prev_date).days > gap_days:
            groups.append([it])
        else:
            groups[-1].append(it)

    chapters: list[dict[str, Any]] = []
    for idx, ch_items in enumerate(groups, start=1):
        ch_rates: list[float] = []
        best_item: tuple[float, WatchedItem] | None = None
        genre_counter: Counter[str] = Counter()
        for it in ch_items:
            for genre in dict.fromkeys(_item_tags(it, "genres")):
                genre_counter[genre] += 1
            u_rates = [it.by_user[u].rate for u in users if u in it.by_user and it.by_user[u].rate is not None]
            if len(u_rates) == len(users):
                avg = _mean([float(r) for r in u_rates])  # type: ignore[arg-type]
                ch_rates.append(avg)
                if best_item is None or avg > best_item[0]:
                    best_item = (avg, it)

        dominant_genre = None
        if genre_counter:
            dominant_genre = sorted(genre_counter.items(), key=lambda item: (-item[1], item[0].lower()))[0][0]

        chapters.append(
            {
                "index": idx,
                "date_from": ch_items[0].watch_date.isoformat() if ch_items[0].watch_date else None,
                "date_to": ch_items[-1].watch_date.isoformat() if ch_items[-1].watch_date else None,
                "count": len(ch_items),
                "avg_rate": round(_mean(ch_rates), 2) if ch_rates else None,
                "dominant_genre": dominant_genre,
                "best_title": (
                    {
                        "id": best_item[1].media_id,
                        "title": best_item[1].title,
                        "type": best_item[1].media_type,
                        "year": best_item[1].year,
                        "poster_url": build_poster_url(best_item[1].poster_url),
                        "avg_rate": round(best_item[0], 2),
                    }
                    if best_item is not None
                    else None
                ),
            }
        )
    return chapters


def _compute_freshness(
    items_by_user: dict[str, list[dict[str, Any]]] | None,
    users: list[str],
    reference_date: date | None = None,
    fresh_years: int = 3,
) -> dict[str, dict[str, Any]]:
    """Split each participant's watch history into fresh (<= 3 years) and classic titles.

    The age of a title is measured from its release year to the day the
    participant watched it (falling back to the report reference date when a
    watch date is missing).  The result powers the per-user "Świeżynki vs
    Wykopaliska" comparison cards.
    """
    reference = reference_date or date.today()
    result: dict[str, dict[str, Any]] = {}

    for user in users:
        fresh: list[dict[str, Any]] = []
        classic: list[dict[str, Any]] = []
        for item in (items_by_user or {}).get(user, []):
            year = _as_int(item.get("year"))
            if year is None:
                continue
            watched_on = _parse_date(item.get("watch_date") or item.get("date"))
            reference_year = watched_on.year if watched_on is not None else reference.year
            age = max(0, reference_year - year)
            rate = _normalize_rate(item.get("rate"))
            entry = {
                "id": item.get("id"),
                "title": item.get("title") or "(brak tytułu)",
                "type": item.get("type", "movie"),
                "year": year,
                "rate": rate,
                "poster_url": build_poster_url(item.get("poster_url")),
            }
            if age <= fresh_years:
                fresh.append(entry)
            else:
                classic.append(entry)

        def _top_rated(entries: list[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
            ordered = sorted(
                entries,
                key=lambda entry: (
                    -(entry["rate"] if entry["rate"] is not None else -1),
                    entry["title"].lower(),
                ),
            )
            return ordered[:limit]

        def _avg(entries: list[dict[str, Any]]) -> float | None:
            rates = [float(entry["rate"]) for entry in entries if entry["rate"] is not None]
            return round(_mean(rates), 2) if rates else None

        total = len(fresh) + len(classic)
        result[user] = {
            "fresh_count": len(fresh),
            "classic_count": len(classic),
            "total": total,
            "fresh_avg": _avg(fresh),
            "classic_avg": _avg(classic),
            "fresh_ratio_pct": round((len(fresh) / total) * 100.0, 1) if total else 0.0,
            "fresh_top": _top_rated(fresh),
            "classic_top": _top_rated(classic),
            "fresh_years": fresh_years,
        }

    return result


def _rank_tag_stats(
    items: list[dict[str, Any]],
    bucket: str,
    users: list[str] | None = None,
    min_titles: int = 1,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build ranked tag statistics (count + average rating) for one tag bucket."""
    acc: dict[str, dict[str, Any]] = {}
    for item in items:
        entities = _item_tag_entities(item, bucket)
        if not entities:
            continue
        avg = _item_average_rate(item, users)
        seen_names: set[str] = set()
        for entity in entities:
            name = entity["name"]
            if name in seen_names:
                continue
            seen_names.add(name)
            entry = acc.setdefault(
                name,
                {"id": None, "name": name, "count": 0, "rated_count": 0, "rates": []},
            )
            if entry["id"] is None and entity.get("id") is not None:
                entry["id"] = entity["id"]
            entry["count"] += 1
            if avg is not None:
                entry["rated_count"] += 1
                entry["rates"].append(avg)

    ranked: list[dict[str, Any]] = []
    for entry in acc.values():
        rates: list[float] = entry.pop("rates")
        entry["avg_rate"] = round(_mean(rates), 2) if rates else None
        ranked.append(entry)

    most = sorted(
        [entry for entry in ranked if entry["count"] >= min_titles],
        key=lambda entry: (-entry["count"], -(entry["avg_rate"] or 0.0), entry["name"]),
    )
    best = sorted(
        [
            entry
            for entry in ranked
            if entry["rated_count"] >= max(2, min_titles) and entry["avg_rate"] is not None
        ],
        key=lambda entry: (-(entry["avg_rate"] or 0.0), -entry["rated_count"], entry["name"]),
    )
    return [dict(entry, rank=idx + 1) for idx, entry in enumerate(most)], [
        dict(entry, rank=idx + 1) for idx, entry in enumerate(best)
    ]



def _compute_people(
    titles: list[dict[str, Any]],
    users: list[str],
    items_by_user: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Rank actors and directors for the selected group and for each participant."""
    group: dict[str, Any] = {}
    for bucket in ("actors", "directors"):
        most, best = _rank_tag_stats(titles, bucket, users=users, min_titles=1)
        group[bucket] = {"most_watched": most[:10], "best_rated": best[:10]}

    per_user: dict[str, Any] = {}
    for user in users:
        user_items = (items_by_user or {}).get(user, [])
        per_user[user] = {}
        for bucket in ("actors", "directors"):
            most, best = _rank_tag_stats(user_items, bucket, users=None, min_titles=1)
            per_user[user][bucket] = {"most_watched": most[:5], "best_rated": best[:5]}

    return {"group": group, "by_user": per_user}


def _compute_cinema(titles: list[dict[str, Any]], users: list[str]) -> dict[str, Any]:
    """Compute cinema attendance and shared cinema outings (same title + same day)."""
    by_user = {u: 0 for u in users}
    titles_with_cinema = 0
    outings: list[dict[str, Any]] = []

    for item in titles:
        seen_by_date: dict[str, list[str]] = defaultdict(list)
        seen_any = False
        for user in users:
            entry = item.get("by_user", {}).get(user, {})
            if entry.get("seen_in_cinema"):
                seen_any = True
                by_user[user] += 1
                if entry.get("date"):
                    seen_by_date[str(entry["date"])].append(user)
        if seen_any:
            titles_with_cinema += 1
        for outing_date, outing_users in seen_by_date.items():
            if len(outing_users) >= 2:
                outings.append(
                    {
                        "id": item.get("id"),
                        "title": item.get("title"),
                        "year": item.get("year"),
                        "type": item.get("type"),
                        "poster_url": item.get("poster_url"),
                        "date": outing_date,
                        "users": outing_users,
                    }
                )

    total = len(titles)
    return {
        "by_user": by_user,
        "titles_with_cinema": titles_with_cinema,
        "pct": round((titles_with_cinema / total) * 100.0, 1) if total else 0.0,
        "shared_outings": sorted(outings, key=lambda o: (o["date"] or "", o["title"] or ""), reverse=True),
        "shared_outing_count": len(outings),
    }


def _compute_watchlist(users: list[str], watchlist_by_user: dict[str, list[dict[str, Any]]] | None) -> dict[str, Any]:
    """Merge watchlists and expose titles shared by every selected participant."""
    watchlist_by_user = watchlist_by_user or {}
    by_user = {u: len(watchlist_by_user.get(u, [])) for u in users}
    merged: dict[tuple[str, int], dict[str, Any]] = {}

    for user in users:
        for item in watchlist_by_user.get(user, []):
            key = (item.get("type", "movie"), int(item["id"]))
            entry = merged.get(key)
            if entry is None:
                entry = {
                    "id": int(item["id"]),
                    "title": item.get("title") or "(brak tytułu)",
                    "type": item.get("type", "movie"),
                    "year": item.get("year"),
                    "poster_url": item.get("poster_url"),
                    "community_rate": item.get("community_rate"),
                    "critics_rate": item.get("critics_rate"),
                    "tags": _default_tags(item.get("tags")),
                    "users": [],
                    "by_user": {},
                }
                merged[key] = entry
            if user not in entry["users"]:
                entry["users"].append(user)
            entry["by_user"][user] = {
                "priority": item.get("priority"),
                "date": item.get("watchlist_date").isoformat()
                if isinstance(item.get("watchlist_date"), date)
                else item.get("watchlist_date"),
            }

    all_items = list(merged.values())
    shared = [item for item in all_items if users and all(u in item["users"] for u in users)]
    shared.sort(key=lambda it: (it.get("title") or "").lower())
    return {
        "by_user": by_user,
        "total": len(all_items),
        "shared_count": len(shared),
        "shared": shared,
        "any_count": len([item for item in all_items if len(item["users"]) >= 2]),
    }



def _build_dataset(
    users: list[str],
    items_by_user: dict[str, list[dict[str, Any]]] | None,
    watchlist_by_user: dict[str, list[dict[str, Any]]] | None,
    fallback_items: list[WatchedItem | WatchedPair],
) -> dict[str, Any]:
    """Build the full per-user dataset injected into the interactive HTML report."""
    merged: dict[tuple[str, int], dict[str, Any]] = {}

    def merge_item(user: str, item: dict[str, Any]) -> None:
        key = (item.get("type", "movie"), int(item["id"]))
        entry = merged.get(key)
        if entry is None:
            entry = {
                "id": int(item["id"]),
                "title": item.get("title") or "(brak tytułu)",
                "type": item.get("type", "movie"),
                "year": item.get("year"),
                "end_year": item.get("end_year"),
                "original_title": item.get("original_title"),
                "poster_url": item.get("poster_url"),
                "community_rate": item.get("community_rate"),
                "community_votes": item.get("community_votes"),
                "critics_rate": item.get("critics_rate"),
                "duration_minutes": item.get("duration_minutes"),
                "episodes_count": item.get("episodes_count"),
                "seasons_count": item.get("seasons_count"),
                "tags": _default_tags(item.get("tags")),
                "by_user": {},
            }
            merged[key] = entry
        else:
            for field in ("year", "end_year", "poster_url", "community_rate", "community_votes", "critics_rate", "duration_minutes"):
                if entry.get(field) is None and item.get(field) is not None:
                    entry[field] = item.get(field)

        entry["by_user"][user] = {
            "rate": _normalize_rate(item.get("rate")),
            "date": item.get("watch_date").isoformat() if isinstance(item.get("watch_date"), date) else item.get("date"),
            "comment": _normalize_comment(item.get("comment")),
            "favorite": bool(item.get("favorite", False)),
            "seen_in_cinema": bool(item.get("seen_in_cinema", False)),
        }

    has_context_items = bool(items_by_user) and any(items_by_user.get(u) for u in users)
    if has_context_items:
        for user in users:
            for item in items_by_user.get(user, []):
                merge_item(user, item)
    else:
        for raw in fallback_items:
            item = _item_to_dict(_coerce_item(raw, users), users)
            for user in users:
                if user in item.get("by_user", {}):
                    merge_item(user, {**item, **item["by_user"][user]})

    items = sorted(merged.values(), key=lambda it: ((it.get("title") or "").lower(), it.get("id") or 0))

    watchlist_merged: dict[tuple[str, int], dict[str, Any]] = {}
    for user in users:
        for item in (watchlist_by_user or {}).get(user, []):
            key = (item.get("type", "movie"), int(item["id"]))
            entry = watchlist_merged.get(key)
            if entry is None:
                entry = {
                    "id": int(item["id"]),
                    "title": item.get("title") or "(brak tytułu)",
                    "type": item.get("type", "movie"),
                    "year": item.get("year"),
                    "poster_url": item.get("poster_url"),
                    "community_rate": item.get("community_rate"),
                    "community_votes": item.get("community_votes"),
                    "critics_rate": item.get("critics_rate"),
                    "tags": _default_tags(item.get("tags")),
                    "users": [],
                    "by_user": {},
                }
                watchlist_merged[key] = entry
            if user not in entry["users"]:
                entry["users"].append(user)
            entry["by_user"][user] = {
                "priority": item.get("priority"),
                "date": item.get("watchlist_date").isoformat()
                if isinstance(item.get("watchlist_date"), date)
                else item.get("watchlist_date"),
            }

    watchlist = sorted(
        watchlist_merged.values(), key=lambda it: ((it.get("title") or "").lower(), it.get("id") or 0)
    )
    return {"users": users, "items": items, "watchlist": watchlist}



def compute_summary(
    pairs: Iterable[WatchedItem | WatchedPair],
    person_a: str = "Osoba A",
    person_b: str = "Osoba B",
    period: str = "last_year",
    date_from: str | date | datetime | None = None,
    date_to: str | date | datetime | None = None,
    reference_date: date | None = None,
    participants: list[str] | None = None,
) -> dict[str, Any]:
    """Compute full N-user analytical summary dictionary from watched-together items."""
    profile_ctx = getattr(pairs, "context", None)
    result_participants = getattr(pairs, "participants", None)

    if participants is not None:
        users = list(dict.fromkeys(u.strip() for u in participants if u and u.strip()))
    elif result_participants and not (
        set(result_participants) == {"Osoba A", "Osoba B"} and (person_a != "Osoba A" or person_b != "Osoba B")
    ):
        users = list(result_participants)
    else:
        users = [person_a, person_b]

    if len(users) < 2:
        raise ValueError("At least 2 distinct participants are required.")

    coerced = [_coerce_item(p, users) for p in pairs]
    filtered, start_dt, end_dt = filter_pairs(
        coerced,
        period=period,
        date_from=date_from,
        date_to=date_to,
        reference_date=reference_date,
    )

    # Basics
    movies_count = sum(1 for p in filtered if p.media_type == "movie")
    series_count = sum(1 for p in filtered if p.media_type == "series")
    movie_durations = [
        p.duration_minutes for p in filtered if p.media_type == "movie" and p.duration_minutes is not None
    ]
    series_durations = [
        p.duration_minutes for p in filtered if p.media_type == "series" and p.duration_minutes is not None
    ]
    total_duration_minutes = sum(movie_durations) if movie_durations else None
    series_duration_minutes = sum(series_durations) if series_durations else None

    dated = sorted([p for p in filtered if p.watch_date is not None], key=lambda p: p.watch_date)  # type: ignore[arg-type]
    first_watch = dated[0].watch_date.isoformat() if dated and dated[0].watch_date else None
    last_watch = dated[-1].watch_date.isoformat() if dated and dated[-1].watch_date else None

    # Ratings (items where ALL participants have rate >= 1)
    rated_items = [
        p
        for p in filtered
        if all(u in p.by_user and _normalize_rate(p.by_user[u].rate) is not None for u in users)
    ]

    rates_by_user: dict[str, list[float]] = {u: [] for u in users}
    spreads: list[int] = []
    for p in rated_items:
        item_rates: list[int] = []
        for u in users:
            r = int(_normalize_rate(p.by_user[u].rate))  # type: ignore[arg-type]
            rates_by_user[u].append(float(r))
            item_rates.append(r)
        spreads.append(max(item_rates) - min(item_rates))

    by_user_ratings: dict[str, dict[str, Any]] = {}
    for u in users:
        u_rates = rates_by_user[u]
        dist = {str(i): 0 for i in range(1, 11)}
        for r in u_rates:
            ri = int(r)
            if 1 <= ri <= 10:
                dist[str(ri)] += 1
        by_user_ratings[u] = {
            "name": u,
            "mean": round(_mean(u_rates), 2),
            "std": round(_std(u_rates), 2),
            "distribution": dist,
        }

    # Pairwise matrix & Pearson correlation
    pairwise: list[dict[str, Any]] = []
    for u1, u2 in combinations(users, 2):
        r1 = rates_by_user[u1]
        r2 = rates_by_user[u2]
        pair_spreads = [abs(a - b) for a, b in zip(r1, r2)]
        pairwise.append(
            {
                "user_a": u1,
                "user_b": u2,
                "rated_count": len(r1),
                "agreement_pct": _agreement_pct_from_spreads(pair_spreads),
                "pearson_r": _pearson(r1, r2),
                "mean_diff": round(_mean(r1) - _mean(r2), 2) if r1 else 0.0,
            }
        )
    pairwise.sort(key=lambda p: (-p["agreement_pct"], p["user_a"], p["user_b"]))

    if len(users) == 2:
        pearson_r = pairwise[0]["pearson_r"] if pairwise else None
    else:
        valid_pearsons = [p["pearson_r"] for p in pairwise if p["pearson_r"] is not None]
        pearson_r = round(_mean(valid_pearsons), 4) if valid_pearsons else None

    if rated_items:
        means_list = [(u, by_user_ratings[u]["mean"]) for u in users]
        stds_list = [(u, by_user_ratings[u]["std"]) for u in users]
        min_mean_u, min_mean = min(means_list, key=lambda x: x[1])
        _, max_mean = max(means_list, key=lambda x: x[1])
        harsher_person = min_mean_u if max_mean > min_mean else None
        harsher_by = round(max_mean - min_mean, 2)

        _, min_std = min(stds_list, key=lambda x: x[1])
        max_std_u, max_std = max(stds_list, key=lambda x: x[1])
        wider_spread_person = max_std_u if max_std > min_std else None
    else:
        harsher_person = None
        harsher_by = 0.0
        wider_spread_person = None

    quadrants = {"shared_hits": 0, "shared_flops": 0, "controversies": 0, "middle": 0}
    for idx, p in enumerate(rated_items):
        sp = spreads[idx]
        u_rates = [int(rates_by_user[u][idx]) for u in users]
        if sp >= 3:
            quadrants["controversies"] += 1
        elif all(r >= 8 for r in u_rates):
            quadrants["shared_hits"] += 1
        elif all(r <= 4 for r in u_rates):
            quadrants["shared_flops"] += 1
        else:
            quadrants["middle"] += 1


    # Extremes
    rated_dicts = [_item_to_dict(p, users) for p in rated_items]
    top_3 = sorted(
        rated_dicts,
        key=lambda d: (-d["avg_rate"], d["spread"], d["title"]),
    )[:3]
    bottom_3 = sorted(
        rated_dicts,
        key=lambda d: (d["avg_rate"], d["spread"], d["title"]),
    )[:3]
    biggest_disagreements_3 = sorted(
        rated_dicts,
        key=lambda d: (-d["spread"], -d["avg_rate"], d["title"]),
    )[:3]

    hidden_gems = sorted(
        [
            d
            for d in rated_dicts
            if d["avg_rate"] >= 8.0 and d["community_rate"] is not None and d["community_rate"] < 6.5
        ],
        key=lambda d: (-(d["avg_rate"] - d["community_rate"]), -d["avg_rate"], d["title"]),
    )
    overhyped = sorted(
        [
            d
            for d in rated_dicts
            if d["avg_rate"] <= 5.0 and d["community_rate"] is not None and d["community_rate"] >= 7.5
        ],
        key=lambda d: (-(d["community_rate"] - d["avg_rate"]), d["avg_rate"], d["title"]),
    )

    # Crowd & Critics
    rated_movies = [p for p in rated_items if p.media_type == "movie"]
    rated_series = [p for p in rated_items if p.media_type == "series"]
    crowd_and_critics = {
        "overall": _compute_crowd_group(rated_items, users),
        "movies": _compute_crowd_group(rated_movies, users),
        "series": _compute_crowd_group(rated_series, users),
    }

    # Favorites
    all_title_dicts = [_item_to_dict(p, users) for p in filtered]
    favorites_by_user_count = {
        u: sum(1 for p in filtered if u in p.by_user and p.by_user[u].favorite)
        for u in users
    }
    shared_favorites = sorted(
        [d for d in all_title_dicts if all(d["by_user"][u]["favorite"] for u in users)],
        key=lambda d: (-(d["avg_rate"] or 0.0), d["title"]),
    )
    any_favorites = sorted(
        [d for d in all_title_dicts if any(d["by_user"][u]["favorite"] for u in users)],
        key=lambda d: (-(d["avg_rate"] or 0.0), d["title"]),
    )

    # Eras, Decades & Age buckets
    with_year = [p for p in filtered if p.year is not None]

    decade_acc: dict[int, list[WatchedItem]] = defaultdict(list)
    for p in with_year:
        dec = (p.year // 10) * 10  # type: ignore[operator]
        decade_acc[dec].append(p)
    decades = []
    for dec in sorted(decade_acc):
        items = decade_acc[dec]
        dec_rates = []
        for p in items:
            u_r = [p.by_user[u].rate for u in users if u in p.by_user and p.by_user[u].rate is not None]
            if len(u_r) == len(users):
                dec_rates.append(_mean([float(r) for r in u_r]))  # type: ignore[arg-type]
        decades.append(
            {
                "decade": f"{dec}s",
                "year_start": dec,
                "count": len(items),
                "avg_rate": round(_mean(dec_rates), 2) if dec_rates else None,
            }
        )

    age_buckets = _compute_age_buckets(filtered, users)

    # Dynamics over time & Chapters
    monthly_acc: dict[str, list[WatchedItem]] = defaultdict(list)
    for p in dated:
        key = p.watch_date.strftime("%Y-%m")  # type: ignore[union-attr]
        monthly_acc[key].append(p)

    monthly = []
    for month_key in sorted(monthly_acc):
        items = monthly_acc[month_key]
        m_spreads = []
        for p in items:
            u_r = [p.by_user[u].rate for u in users if u in p.by_user and p.by_user[u].rate is not None]
            if len(u_r) == len(users):
                m_spreads.append(max(u_r) - min(u_r))  # type: ignore[operator]
        monthly.append(
            {
                "month": month_key,
                "count": len(items),
                "agreement_pct": _agreement_pct_from_spreads(m_spreads) if m_spreads else None,
            }
        )

    record_month = max(monthly, key=lambda m: (m["count"], m["month"])) if monthly else None

    longest_gap_days = 0
    if len(dated) >= 2:
        unique_dates = sorted({p.watch_date for p in dated if p.watch_date is not None})
        if len(unique_dates) >= 2:
            longest_gap_days = max(
                (unique_dates[i] - unique_dates[i - 1]).days for i in range(1, len(unique_dates))
            )

    chapters = _compute_chapters(dated, users, gap_days=60)

    all_titles = sorted(
        all_title_dicts,
        key=lambda d: (d["date"] or "", d["title"]),
        reverse=True,
    )


    items_by_user: dict[str, list[dict[str, Any]]] | None = None
    watchlist_by_user: dict[str, list[dict[str, Any]]] | None = None
    if profile_ctx is not None and "profiles" in profile_ctx:
        # Map profile_ctx keys if default placeholders were used
        ctx_profiles = profile_ctx["profiles"]
        ctx_recs = profile_ctx["recommendations"]
        items_by_user = profile_ctx.get("items_by_user")
        watchlist_by_user = profile_ctx.get("watchlist_by_user")
        if set(ctx_profiles.keys()) == {"Osoba A", "Osoba B"} and set(users) != {"Osoba A", "Osoba B"} and len(users) == 2:
            profiles = {users[0]: ctx_profiles["Osoba A"], users[1]: ctx_profiles["Osoba B"]}
            recommendations = {users[0]: ctx_recs["Osoba A"], users[1]: ctx_recs["Osoba B"]}
            if items_by_user and {"Osoba A", "Osoba B"}.issubset(items_by_user):
                items_by_user = {users[0]: items_by_user["Osoba A"], users[1]: items_by_user["Osoba B"]}
            if watchlist_by_user and {"Osoba A", "Osoba B"}.issubset(watchlist_by_user):
                watchlist_by_user = {users[0]: watchlist_by_user["Osoba A"], users[1]: watchlist_by_user["Osoba B"]}
        else:
            profiles = ctx_profiles
            recommendations = ctx_recs
    else:
        profiles = {
            u: {
                "total_count": len(filtered),
                "movies_count": movies_count,
                "series_count": series_count,
                "shared_count": len(filtered),
                "coverage_pct": 100.0 if filtered else 0.0,
                "mean_all": by_user_ratings[u]["mean"] if rated_items else None,
                "mean_solo": None,
                "mean_together": by_user_ratings[u]["mean"] if rated_items else None,
                "solo_rated_count": 0,
                "favorites_count": favorites_by_user_count[u],
                "cinema_count": sum(
                    1 for p in filtered if u in p.by_user and p.by_user[u].seen_in_cinema
                ),
                "watchlist_count": 0,
            }
            for u in users
        }
        recommendations = {u: [] for u in users}

    if items_by_user is None:
        items_by_user = {}
        for user in users:
            items_by_user[user] = [
                {**title_dict, **title_dict["by_user"][user]}
                for title_dict in all_title_dicts
                if user in title_dict.get("by_user", {})
            ]

    # Labels, countries, awards, people, cinema & watchlist
    people = _compute_people(all_titles, users, items_by_user)
    genres_most, genres_best = _rank_tag_stats(all_titles, "genres", users=users, min_titles=1)
    countries_most, countries_best = _rank_tag_stats(all_titles, "countries", users=users, min_titles=1)
    awards_most, awards_best = _rank_tag_stats(all_titles, "awards", users=users, min_titles=1)
    award_titles = [t for t in all_titles if _item_tags(t, "awards")]
    awards = {
        "count": len(award_titles),
        "pct": round((len(award_titles) / len(all_titles)) * 100.0, 1) if all_titles else 0.0,
        "titles": award_titles,
        "most_watched": awards_most[:10],
        "best_rated": awards_best[:10],
    }
    genres_by_user: dict[str, dict[str, Any]] = {}
    for user in users:
        user_most, user_best = _rank_tag_stats(
            (items_by_user or {}).get(user, []),
            "genres",
            users=None,
            min_titles=1,
        )
        genres_by_user[user] = {
            "most_watched": user_most[:12],
            "best_rated": user_best[:12],
        }
    genres = {
        "most_watched": genres_most[:12],
        "best_rated": genres_best[:12],
        "by_user": genres_by_user,
    }
    countries = {"most_watched": countries_most[:12], "best_rated": countries_best[:12]}
    cinema = _compute_cinema(all_titles, users)
    watchlist = _compute_watchlist(users, watchlist_by_user)
    freshness = _compute_freshness(items_by_user, users, reference_date=reference_date)

    dataset = _build_dataset(users, items_by_user, watchlist_by_user, filtered)
    dataset_awards = [item for item in dataset["items"] if _item_tags(item, "awards")]


    return {
        "meta": {
            "participants": users,
            "period": period,
            "date_from": start_dt.isoformat() if start_dt else None,
            "date_to": end_dt.isoformat() if end_dt else None,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "report_version": "1.2.1",
        },
        "basics": {
            "total_count": len(filtered),
            "movies_count": movies_count,
            "series_count": series_count,
            "total_duration_minutes": total_duration_minutes,
            "movies_duration_minutes": total_duration_minutes,
            "series_duration_minutes": series_duration_minutes,
            "first_watch_date": first_watch,
            "last_watch_date": last_watch,
        },
        "ratings": {
            "rated_count": len(rated_items),
            "agreement_pct": _agreement_pct_from_spreads(spreads),
            "pearson_r": pearson_r,
            "by_user": by_user_ratings,
            "pairwise": pairwise,
            "bias": {
                "harsher_person": harsher_person,
                "harsher_by": harsher_by,
                "wider_spread_person": wider_spread_person,
            },
            "quadrants": quadrants,
        },
        "profiles": profiles,
        "recommendations": recommendations,
        "crowd_and_critics": crowd_and_critics,
        "favorites": {
            "by_user_count": favorites_by_user_count,
            "shared_count": len(shared_favorites),
            "shared": shared_favorites,
            "any_count": len(any_favorites),
            "any": any_favorites,
        },
        "extremes": {
            "top_3": top_3,
            "bottom_3": bottom_3,
            "biggest_disagreements_3": biggest_disagreements_3,
            "hidden_gems": hidden_gems,
            "overhyped": overhyped,
        },
        "people": people,
        "genres": genres,
        "countries": countries,
        "awards": awards,
        "cinema": cinema,
        "watchlist": watchlist,
        "genres_and_eras": {
            "decades": decades,
            "age_buckets": age_buckets,
            "freshness": freshness,
        },
        "dynamics": {
            "monthly": monthly,
            "record_month": record_month,
            "longest_gap_days": longest_gap_days,
            "chapters": chapters,
        },
        "titles": all_titles,
        "dataset": {
            **dataset,
            "award_count": len(dataset_awards),
        },
    }

