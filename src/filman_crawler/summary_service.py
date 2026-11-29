"""Analytical engine for N-user watched-together movie and series summaries."""

from __future__ import annotations

import math
import os
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

FILMWEB_POSTER_BASE = "https://fwcdn.pl/fpo/"
_POSTER_EXT_RE = re.compile(r"\.\$\.[a-zA-Z0-9]+$")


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


@dataclass(frozen=True)
class UserWatchEntry:
    """Single participant's watch record for a title."""

    rate: int | None = None
    watch_date: date | None = None
    comment: str | None = None
    favorite: bool = False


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
    critics_rate: float | None = None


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


def list_people(db_url: str | None = None) -> list[dict[str, Any]]:
    """Return available Filmweb users from the database with watched counts."""
    db_path = _resolve_sqlite_path(db_url)
    if not db_path.exists():
        return []
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT m.filmweb_id,
                   m.user_id,
                   COALESCE((SELECT COUNT(*) FROM filmweb_user_watched_movies wm WHERE wm.filmweb_id = m.filmweb_id), 0) AS movies_count,
                   COALESCE((SELECT COUNT(*) FROM filmweb_user_watched_series ws WHERE ws.filmweb_id = m.filmweb_id), 0) AS series_count
            FROM filmweb_user_mapping m
            ORDER BY m.id ASC
            """
        ).fetchall()
        return [
            {
                "filmweb_id": r["filmweb_id"],
                "user_id": r["user_id"],
                "movies_count": int(r["movies_count"]),
                "series_count": int(r["series_count"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def _fetch_user_watched(
    conn: sqlite3.Connection,
    media_table: str,
    watched_table: str,
    media_type: str,
    filmweb_id: str,
) -> list[dict[str, Any]]:
    sql = f"""
        SELECT m.id AS media_id,
               m.title AS title,
               m.year AS year,
               m.poster_url AS poster_url,
               m.community_rate AS community_rate,
               m.critics_rate AS critics_rate,
               w.date AS watch_date,
               w.rate AS rate,
               w.comment AS comment,
               w.favorite AS favorite
        FROM {watched_table} w
        INNER JOIN {media_table} m
            ON m.id = w.id_media
        WHERE w.filmweb_id = ?
    """
    rows = conn.execute(sql, (filmweb_id,)).fetchall()
    items: list[dict[str, Any]] = []
    for r in rows:
        items.append(
            {
                "id": int(r["media_id"]),
                "title": r["title"] or "(brak tytułu)",
                "type": media_type,
                "year": int(r["year"]) if r["year"] is not None else None,
                "poster_url": build_poster_url(r["poster_url"]),
                "community_rate": _normalize_float_rate(r["community_rate"]),
                "critics_rate": _normalize_float_rate(r["critics_rate"]),
                "watch_date": _parse_date(r["watch_date"]),
                "rate": _normalize_rate(r["rate"]),
                "comment": _normalize_comment(r["comment"]),
                "favorite": bool(r["favorite"]),
            }
        )
    return items


def _build_group_context(
    users: list[str],
    items_by_user: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Compute per-participant profile totals, solo vs shared ratings, and recommendations."""
    keys_by_user = {
        u: {(it["type"], it["id"]) for it in items_by_user[u]}
        for u in users
    }
    shared_keys = set.intersection(*(keys_by_user[u] for u in users)) if users else set()

    profiles: dict[str, dict[str, Any]] = {}
    for u in users:
        items = items_by_user[u]
        solo_items = [it for it in items if (it["type"], it["id"]) not in shared_keys]
        movies_count = sum(1 for it in items if it["type"] == "movie")
        series_count = sum(1 for it in items if it["type"] == "series")
        total = len(items)
        coverage = round((len(shared_keys) / total) * 100.0, 1) if total > 0 else 0.0

        all_rates = [float(it["rate"]) for it in items if it["rate"] is not None]
        solo_rates = [float(it["rate"]) for it in solo_items if it["rate"] is not None]
        together_rates = [
            float(it["rate"])
            for it in items
            if it["rate"] is not None and (it["type"], it["id"]) in shared_keys
        ]
        favorites_count = sum(1 for it in items if it["favorite"])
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
        }

    # Recommendations per user: top 6 titles rated >= 8 or favorite=True by others that user hasn't seen
    recommendations: dict[str, list[dict[str, Any]]] = {}
    for target_user in users:
        seen_by_target = keys_by_user[target_user]
        candidates_map: dict[tuple[str, int], dict[str, Any]] = {}
        for other_user in users:
            if other_user == target_user:
                continue
            for it in items_by_user[other_user]:
                key = (it["type"], it["id"])
                if key in seen_by_target:
                    continue
                is_strong = (it["rate"] is not None and it["rate"] >= 8) or it["favorite"]
                if not is_strong:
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
                        "rate": it["rate"],
                        "favorite": it["favorite"],
                        "recommended_by": [other_user],
                    }
                else:
                    existing = candidates_map[key]
                    existing["recommended_by"].append(other_user)
                    if it["favorite"]:
                        existing["favorite"] = True
                    if it["rate"] is not None and (existing["rate"] is None or it["rate"] > existing["rate"]):
                        existing["rate"] = it["rate"]

        rec_list = list(candidates_map.values())
        rec_list.sort(
            key=lambda it: (
                0 if it["favorite"] else 1,
                -len(it["recommended_by"]),
                -(it["rate"] or 0),
                -(it["community_rate"] or 0.0),
                it["title"],
            )
        )
        recommendations[target_user] = rec_list[:6]

    return {
        "profiles": profiles,
        "recommendations": recommendations,
    }


def _export_items_to_normalized(export_payload: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for key, media_type in (("movies", "movie"), ("series", "series")):
        for item in export_payload.get(key, []):
            if "id" not in item:
                continue
            items.append(
                {
                    "id": int(item["id"]),
                    "title": item.get("title") or "(brak tytułu)",
                    "type": media_type,
                    "year": int(item["year"]) if item.get("year") is not None else None,
                    "poster_url": build_poster_url(item.get("poster_url")),
                    "community_rate": _normalize_float_rate(item.get("community_rate")),
                    "critics_rate": _normalize_float_rate(item.get("critics_rate")),
                    "watch_date": _parse_date(item.get("date_watched")),
                    "rate": _normalize_rate(item.get("user_rate")),
                    "comment": _normalize_comment(item.get("comment")),
                    "favorite": bool(item.get("favorite", False)),
                    "duration_minutes": int(item["duration"]) if item.get("duration") is not None else None,
                }
            )
    return items


def _intersect_group_items(
    users: list[str],
    items_by_user: dict[str, list[dict[str, Any]]],
) -> list[WatchedItem]:
    """Compute intersection of watched titles across all users."""
    indexed: dict[str, dict[tuple[str, int], dict[str, Any]]] = {
        u: {(it["type"], it["id"]): it for it in items_by_user[u]}
        for u in users
    }
    if not users:
        return []
    shared_keys = set.intersection(*(set(indexed[u].keys()) for u in users))

    result: list[WatchedItem] = []
    for key in sorted(shared_keys):
        media_type, media_id = key
        records = [indexed[u][key] for u in users]
        first = records[0]

        title = next((r["title"] for r in records if r.get("title")), "(brak tytułu)")
        year = next((r["year"] for r in records if r.get("year") is not None), None)
        poster_url = next((r["poster_url"] for r in records if r.get("poster_url")), None)
        comm_rate = next((r["community_rate"] for r in records if r.get("community_rate") is not None), None)
        crit_rate = next((r["critics_rate"] for r in records if r.get("critics_rate") is not None), None)
        duration = next((r.get("duration_minutes") for r in records if r.get("duration_minutes") is not None), None)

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
                poster_url=poster_url,
                duration_minutes=duration,
                community_rate=comm_rate,
                critics_rate=crit_rate,
            )
        )
    return result


def group_from_exports(exports: dict[str, dict[str, Any]]) -> WatchedPairsResult:
    """Build WatchedPairsResult from a mapping of {nick: export_json} for N >= 2 users."""
    users = list(exports.keys())
    if len(users) < 2:
        raise ValueError("At least 2 participants are required.")
    items_by_user = {u: _export_items_to_normalized(exports[u]) for u in users}
    shared_items = _intersect_group_items(users, items_by_user)
    context = _build_group_context(users, items_by_user)
    return WatchedPairsResult(shared_items, context=context, participants=users)


def pairs_from_exports(
    export_a: dict[str, Any],
    export_b: dict[str, Any],
    person_a: str = "Osoba A",
    person_b: str = "Osoba B",
) -> WatchedPairsResult:
    """Build WatchedPairsResult from two /filmweb/user/watched/export JSON payloads."""
    return group_from_exports({person_a: export_a, person_b: export_b})


def load_watched_group(users: list[str], db_url: str | None = None) -> WatchedPairsResult:
    """Load all movies and series watched by every user in `users`, plus profile context."""
    dedup_users = list(dict.fromkeys(u.strip() for u in users if u and u.strip()))
    if len(dedup_users) < 2:
        raise ValueError("At least 2 distinct participants are required.")

    db_path = _resolve_sqlite_path(db_url)
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        items_by_user: dict[str, list[dict[str, Any]]] = {}
        for u in dedup_users:
            movies = _fetch_user_watched(
                conn, "filmweb_movies", "filmweb_user_watched_movies", "movie", u
            )
            series = _fetch_user_watched(
                conn, "filmweb_series", "filmweb_user_watched_series", "series", u
            )
            items_by_user[u] = movies + series

        shared_items = _intersect_group_items(dedup_users, items_by_user)
        context = _build_group_context(dedup_users, items_by_user)
        return WatchedPairsResult(shared_items, context=context, participants=dedup_users)
    finally:
        conn.close()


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
                critics_rate=item.critics_rate,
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
        }

    avg_rate = round(_mean([float(r) for r in rates]), 2) if (all_rated and rates) else None
    spread = (max(rates) - min(rates)) if (all_rated and len(rates) >= 2) else None
    if len(dates) >= 2:
        max_days_diff: int | None = (max(dates) - min(dates)).days
    elif len(dates) == 1:
        max_days_diff = 0
    else:
        max_days_diff = None

    return {
        "id": item.media_id,
        "title": item.title,
        "type": item.media_type,
        "year": item.year,
        "date": item.watch_date.isoformat() if item.watch_date else None,
        "poster_url": build_poster_url(item.poster_url),
        "duration_minutes": item.duration_minutes,
        "community_rate": _normalize_float_rate(item.community_rate),
        "critics_rate": _normalize_float_rate(item.critics_rate),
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
        by_user[u] = {
            "mean": mean_u,
            "vs_community": round(mean_u - mean_comm, 2) if (mean_u is not None and mean_comm is not None) else None,
            "vs_critics": round(mean_u - mean_crit, 2) if (mean_u is not None and mean_crit is not None) else None,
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


def _compute_chapters(dated_items: list[WatchedItem], users: list[str], gap_days: int = 30) -> list[dict[str, Any]]:
    """Split chronological watch history into chapters whenever gap > 30 days."""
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
        for it in ch_items:
            u_rates = [it.by_user[u].rate for u in users if u in it.by_user and it.by_user[u].rate is not None]
            if len(u_rates) == len(users):
                avg = _mean([float(r) for r in u_rates])  # type: ignore[arg-type]
                ch_rates.append(avg)
                if best_item is None or avg > best_item[0]:
                    best_item = (avg, it)

        chapters.append(
            {
                "index": idx,
                "date_from": ch_items[0].watch_date.isoformat() if ch_items[0].watch_date else None,
                "date_to": ch_items[-1].watch_date.isoformat() if ch_items[-1].watch_date else None,
                "count": len(ch_items),
                "avg_rate": round(_mean(ch_rates), 2) if ch_rates else None,
                "best_title": (
                    {
                        "title": best_item[1].title,
                        "year": best_item[1].year,
                        "avg_rate": round(best_item[0], 2),
                    }
                    if best_item is not None
                    else None
                ),
            }
        )
    return chapters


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
    durations = [p.duration_minutes for p in filtered if p.duration_minutes is not None]
    total_duration_minutes = sum(durations) if durations else None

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
        max_mean_u, max_mean = max(means_list, key=lambda x: x[1])
        harsher_person = min_mean_u if max_mean > min_mean else None
        harsher_by = round(max_mean - min_mean, 2)

        min_std_u, min_std = min(stds_list, key=lambda x: x[1])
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
    years = [p.year for p in filtered if p.year is not None]
    avg_year = round(_mean([float(y) for y in years]), 1) if years else None
    with_year = [p for p in filtered if p.year is not None]
    oldest_pair = min(with_year, key=lambda p: (p.year, p.title)) if with_year else None  # type: ignore[arg-type]
    newest_pair = max(with_year, key=lambda p: (p.year, p.title)) if with_year else None  # type: ignore[arg-type]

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

    chapters = _compute_chapters(dated, users, gap_days=30)

    all_titles = sorted(
        all_title_dicts,
        key=lambda d: (d["date"] or "", d["title"]),
        reverse=True,
    )

    if profile_ctx is not None and "profiles" in profile_ctx:
        # Map profile_ctx keys if default placeholders were used
        ctx_profiles = profile_ctx["profiles"]
        ctx_recs = profile_ctx["recommendations"]
        if set(ctx_profiles.keys()) == {"Osoba A", "Osoba B"} and set(users) != {"Osoba A", "Osoba B"} and len(users) == 2:
            profiles = {users[0]: ctx_profiles["Osoba A"], users[1]: ctx_profiles["Osoba B"]}
            recommendations = {users[0]: ctx_recs["Osoba A"], users[1]: ctx_recs["Osoba B"]}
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
            }
            for u in users
        }
        recommendations = {u: [] for u in users}

    return {
        "meta": {
            "participants": users,
            "period": period,
            "date_from": start_dt.isoformat() if start_dt else None,
            "date_to": end_dt.isoformat() if end_dt else None,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        },
        "basics": {
            "total_count": len(filtered),
            "movies_count": movies_count,
            "series_count": series_count,
            "total_duration_minutes": total_duration_minutes,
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
        "crowd_and_critics": crowd_and_critics,
        "favorites": {
            "by_user_count": favorites_by_user_count,
            "shared_count": len(shared_favorites),
            "shared": shared_favorites,
            "any_count": len(any_favorites),
            "any": any_favorites,
        },
        "recommendations": recommendations,
        "extremes": {
            "top_3": top_3,
            "bottom_3": bottom_3,
            "biggest_disagreements_3": biggest_disagreements_3,
            "hidden_gems": hidden_gems,
            "overhyped": overhyped,
        },
        "genres_and_eras": {
            "avg_year": avg_year,
            "oldest_title": (
                {"title": oldest_pair.title, "year": oldest_pair.year} if oldest_pair else None
            ),
            "newest_title": (
                {"title": newest_pair.title, "year": newest_pair.year} if newest_pair else None
            ),
            "decades": decades,
            "age_buckets": age_buckets,
        },
        "dynamics": {
            "monthly": monthly,
            "record_month": record_month,
            "longest_gap_days": longest_gap_days,
            "chapters": chapters,
        },
        "titles": all_titles,
    }
