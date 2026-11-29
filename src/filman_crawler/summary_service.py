"""Analytical engine for watched-together movie and series summaries."""

from __future__ import annotations

import math
import os
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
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
class WatchedPair:
    """Single title watched by both users."""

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
    """List of WatchedPair with optional full-profile context attached."""

    def __init__(
        self,
        items: Iterable[WatchedPair] = (),
        context: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(items)
        self.context: dict[str, Any] | None = context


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


def _fetch_media_pairs(
    conn: sqlite3.Connection,
    media_table: str,
    watched_table: str,
    media_type: str,
    person_a: str,
    person_b: str,
) -> list[WatchedPair]:
    sql = f"""
        SELECT m.id AS media_id,
               m.title AS title,
               m.year AS year,
               m.poster_url AS poster_url,
               m.community_rate AS community_rate,
               m.critics_rate AS critics_rate,
               wa.date AS date_a,
               wb.date AS date_b,
               wa.rate AS rate_a,
               wb.rate AS rate_b,
               wa.comment AS comment_a,
               wb.comment AS comment_b,
               wa.favorite AS favorite_a,
               wb.favorite AS favorite_b
        FROM {watched_table} wa
        INNER JOIN {watched_table} wb
            ON wa.id_media = wb.id_media
        INNER JOIN {media_table} m
            ON m.id = wa.id_media
        WHERE wa.filmweb_id = ? AND wb.filmweb_id = ?
    """
    rows = conn.execute(sql, (person_a, person_b)).fetchall()
    pairs: list[WatchedPair] = []
    for r in rows:
        watch_date = _parse_date(r["date_a"]) or _parse_date(r["date_b"])
        year = int(r["year"]) if r["year"] is not None else None
        pairs.append(
            WatchedPair(
                media_id=int(r["media_id"]),
                title=r["title"] or "(brak tytułu)",
                media_type=media_type,
                year=year,
                watch_date=watch_date,
                rate_a=_normalize_rate(r["rate_a"]),
                rate_b=_normalize_rate(r["rate_b"]),
                poster_url=build_poster_url(r["poster_url"]),
                community_rate=_normalize_float_rate(r["community_rate"]),
                critics_rate=_normalize_float_rate(r["critics_rate"]),
                comment_a=_normalize_comment(r["comment_a"]),
                comment_b=_normalize_comment(r["comment_b"]),
                favorite_a=bool(r["favorite_a"]),
                favorite_b=bool(r["favorite_b"]),
            )
        )
    return pairs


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
                "rate": _normalize_rate(r["rate"]),
                "comment": _normalize_comment(r["comment"]),
                "favorite": bool(r["favorite"]),
            }
        )
    return items


def _build_profile_context(
    items_a: list[dict[str, Any]],
    items_b: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute profile totals, solo ratings, and non-shared recommendations."""
    keys_a = {(it["type"], it["id"]) for it in items_a}
    keys_b = {(it["type"], it["id"]) for it in items_b}
    shared_keys = keys_a & keys_b

    solo_a = [it for it in items_a if (it["type"], it["id"]) not in keys_b]
    solo_b = [it for it in items_b if (it["type"], it["id"]) not in keys_a]

    def _rec_candidates(solo_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        filtered = [
            it
            for it in solo_items
            if (it["rate"] is not None and it["rate"] >= 8) or it["favorite"]
        ]
        filtered.sort(
            key=lambda it: (
                0 if it["favorite"] else 1,
                -(it["rate"] or 0),
                -(it["community_rate"] or 0.0),
                it["title"],
            )
        )
        return filtered[:6]

    def _profile_summary(items: list[dict[str, Any]], solo_items: list[dict[str, Any]]) -> dict[str, Any]:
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
        return {
            "total_count": total,
            "movies_count": movies_count,
            "series_count": series_count,
            "shared_count": len(shared_keys),
            "coverage_pct": coverage,
            "mean_all": round(_mean(all_rates), 2) if all_rates else None,
            "mean_solo": round(_mean(solo_rates), 2) if solo_rates else None,
            "mean_together": round(_mean(together_rates), 2) if together_rates else None,
            "solo_rated_count": len(solo_rates),
        }

    return {
        "person_a": _profile_summary(items_a, solo_a),
        "person_b": _profile_summary(items_b, solo_b),
        "recommendations": {
            "for_a": _rec_candidates(solo_b),
            "for_b": _rec_candidates(solo_a),
        },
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
                    "rate": _normalize_rate(item.get("user_rate")),
                    "comment": _normalize_comment(item.get("comment")),
                    "favorite": bool(item.get("favorite", False)),
                }
            )
    return items


def pairs_from_exports(export_a: dict[str, Any], export_b: dict[str, Any]) -> WatchedPairsResult:
    """Build WatchedPairsResult from two /filmweb/user/watched/export JSON payloads."""
    pairs: list[WatchedPair] = []
    for key, media_type in (("movies", "movie"), ("series", "series")):
        by_id_a = {item["id"]: item for item in export_a.get(key, []) if "id" in item}
        for item_b in export_b.get(key, []):
            media_id = item_b.get("id")
            item_a = by_id_a.get(media_id)
            if item_a is None:
                continue
            watch_date = _parse_date(item_a.get("date_watched")) or _parse_date(
                item_b.get("date_watched")
            )
            year = item_a.get("year") if item_a.get("year") is not None else item_b.get("year")
            dur = item_a.get("duration") or item_b.get("duration")
            raw_poster = item_a.get("poster_url") or item_b.get("poster_url")
            comm_rate = item_a.get("community_rate")
            if comm_rate is None:
                comm_rate = item_b.get("community_rate")
            crit_rate = item_a.get("critics_rate")
            if crit_rate is None:
                crit_rate = item_b.get("critics_rate")
            pairs.append(
                WatchedPair(
                    media_id=int(media_id),
                    title=item_a.get("title") or item_b.get("title") or "(brak tytułu)",
                    media_type=media_type,
                    year=int(year) if year is not None else None,
                    watch_date=watch_date,
                    rate_a=_normalize_rate(item_a.get("user_rate")),
                    rate_b=_normalize_rate(item_b.get("user_rate")),
                    poster_url=build_poster_url(raw_poster),
                    duration_minutes=int(dur) if dur is not None else None,
                    community_rate=_normalize_float_rate(comm_rate),
                    critics_rate=_normalize_float_rate(crit_rate),
                    comment_a=_normalize_comment(item_a.get("comment")),
                    comment_b=_normalize_comment(item_b.get("comment")),
                    favorite_a=bool(item_a.get("favorite", False)),
                    favorite_b=bool(item_b.get("favorite", False)),
                )
            )

    context = _build_profile_context(
        _export_items_to_normalized(export_a),
        _export_items_to_normalized(export_b),
    )
    return WatchedPairsResult(pairs, context=context)


def load_watched_pairs(
    person_a: str,
    person_b: str,
    db_url: str | None = None,
) -> WatchedPairsResult:
    """Load all movies and series watched by both person_a and person_b, plus profile context."""
    db_path = _resolve_sqlite_path(db_url)
    if not db_path.exists():
        raise FileNotFoundError(f"Database file not found: {db_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        movies = _fetch_media_pairs(
            conn, "filmweb_movies", "filmweb_user_watched_movies", "movie", person_a, person_b
        )
        series = _fetch_media_pairs(
            conn, "filmweb_series", "filmweb_user_watched_series", "series", person_a, person_b
        )
        items_a = _fetch_user_watched(
            conn, "filmweb_movies", "filmweb_user_watched_movies", "movie", person_a
        ) + _fetch_user_watched(
            conn, "filmweb_series", "filmweb_user_watched_series", "series", person_a
        )
        items_b = _fetch_user_watched(
            conn, "filmweb_movies", "filmweb_user_watched_movies", "movie", person_b
        ) + _fetch_user_watched(
            conn, "filmweb_series", "filmweb_user_watched_series", "series", person_b
        )
        context = _build_profile_context(items_a, items_b)
        return WatchedPairsResult(movies + series, context=context)
    finally:
        conn.close()


def filter_pairs(
    pairs: Iterable[WatchedPair],
    period: str = "last_year",
    date_from: str | date | datetime | None = None,
    date_to: str | date | datetime | None = None,
    reference_date: date | None = None,
) -> tuple[list[WatchedPair], date | None, date | None]:
    """Filter pairs by period ('last_year' | 'all') or explicit date_from/date_to.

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
    filtered: list[WatchedPair] = []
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


def _agreement_pct(pairs: list[tuple[int, int]]) -> float:
    if not pairs:
        return 0.0
    scores = [max(0.0, 1.0 - abs(a - b) / 9.0) * 100.0 for a, b in pairs]
    return round(_mean(scores), 1)


def _pair_to_dict(p: WatchedPair) -> dict[str, Any]:
    rate_a = _normalize_rate(p.rate_a)
    rate_b = _normalize_rate(p.rate_b)
    rated = rate_a is not None and rate_b is not None
    avg_rate = round((rate_a + rate_b) / 2.0, 2) if rated else None  # type: ignore[operator]
    diff = abs(rate_a - rate_b) if rated else None  # type: ignore[operator]
    return {
        "id": p.media_id,
        "title": p.title,
        "media_type": p.media_type,
        "year": p.year,
        "date": p.watch_date.isoformat() if p.watch_date else None,
        "rate_a": rate_a,
        "rate_b": rate_b,
        "avg_rate": avg_rate,
        "diff": diff,
        "community_rate": _normalize_float_rate(p.community_rate),
        "critics_rate": _normalize_float_rate(p.critics_rate),
        "comment_a": _normalize_comment(p.comment_a),
        "comment_b": _normalize_comment(p.comment_b),
        "favorite_a": bool(p.favorite_a),
        "favorite_b": bool(p.favorite_b),
        "poster_url": build_poster_url(p.poster_url),
        "duration_minutes": p.duration_minutes,
    }


def _compute_crowd_group(items: list[WatchedPair]) -> dict[str, Any]:
    """Compute Person A/B vs community_rate and critics_rate for a subset of rated pairs."""
    rates_a = [float(_normalize_rate(p.rate_a)) for p in items if _normalize_rate(p.rate_a) is not None]  # type: ignore[arg-type]
    rates_b = [float(_normalize_rate(p.rate_b)) for p in items if _normalize_rate(p.rate_b) is not None]  # type: ignore[arg-type]
    comm = [p.community_rate for p in items if p.community_rate is not None and p.community_rate > 0]
    crit = [p.critics_rate for p in items if p.critics_rate is not None and p.critics_rate > 0]

    mean_a = round(_mean(rates_a), 2) if rates_a else None
    mean_b = round(_mean(rates_b), 2) if rates_b else None
    mean_comm = round(_mean(comm), 2) if comm else None
    mean_crit = round(_mean(crit), 2) if crit else None

    return {
        "count": len(items),
        "mean_a": mean_a,
        "mean_b": mean_b,
        "mean_community": mean_comm,
        "mean_critics": mean_crit,
        "hipster_a_vs_community": round(mean_a - mean_comm, 2) if (mean_a is not None and mean_comm is not None) else None,
        "hipster_b_vs_community": round(mean_b - mean_comm, 2) if (mean_b is not None and mean_comm is not None) else None,
        "hipster_a_vs_critics": round(mean_a - mean_crit, 2) if (mean_a is not None and mean_crit is not None) else None,
        "hipster_b_vs_critics": round(mean_b - mean_crit, 2) if (mean_b is not None and mean_crit is not None) else None,
    }


def compute_summary(
    pairs: Iterable[WatchedPair],
    person_a: str = "Osoba A",
    person_b: str = "Osoba B",
    period: str = "last_year",
    date_from: str | date | datetime | None = None,
    date_to: str | date | datetime | None = None,
    reference_date: date | None = None,
) -> dict[str, Any]:
    """Compute full analytical summary dictionary from watched-together pairs."""
    profile_ctx = getattr(pairs, "context", None)

    filtered, start_dt, end_dt = filter_pairs(
        pairs,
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

    # Ratings (only pairs where BOTH sides have rate >= 1)
    rated_pairs = [
        p
        for p in filtered
        if _normalize_rate(p.rate_a) is not None and _normalize_rate(p.rate_b) is not None
    ]
    rates_a = [float(_normalize_rate(p.rate_a)) for p in rated_pairs]  # type: ignore[arg-type]
    rates_b = [float(_normalize_rate(p.rate_b)) for p in rated_pairs]  # type: ignore[arg-type]
    score_tuples = [
        (int(_normalize_rate(p.rate_a)), int(_normalize_rate(p.rate_b)))  # type: ignore[arg-type]
        for p in rated_pairs
    ]

    mean_a = round(_mean(rates_a), 2)
    mean_b = round(_mean(rates_b), 2)
    std_a = round(_std(rates_a), 2)
    std_b = round(_std(rates_b), 2)

    dist_a = {str(i): 0 for i in range(1, 11)}
    dist_b = {str(i): 0 for i in range(1, 11)}
    for ra, rb in score_tuples:
        if 1 <= ra <= 10:
            dist_a[str(ra)] += 1
        if 1 <= rb <= 10:
            dist_b[str(rb)] += 1

    if rated_pairs:
        if mean_a < mean_b:
            harsher_person = person_a
        elif mean_b < mean_a:
            harsher_person = person_b
        else:
            harsher_person = None
        harsher_by = round(abs(mean_a - mean_b), 2)

        if std_a > std_b:
            wider_spread_person = person_a
        elif std_b > std_a:
            wider_spread_person = person_b
        else:
            wider_spread_person = None
    else:
        harsher_person = None
        harsher_by = 0.0
        wider_spread_person = None

    quadrants = {"shared_hits": 0, "shared_flops": 0, "controversies": 0, "middle": 0}
    for ra, rb in score_tuples:
        if abs(ra - rb) >= 3:
            quadrants["controversies"] += 1
        elif ra >= 8 and rb >= 8:
            quadrants["shared_hits"] += 1
        elif ra <= 4 and rb <= 4:
            quadrants["shared_flops"] += 1
        else:
            quadrants["middle"] += 1

    # Extremes
    rated_dicts = [_pair_to_dict(p) for p in rated_pairs]
    top_3 = sorted(
        rated_dicts,
        key=lambda d: (-d["avg_rate"], d["diff"], d["title"]),
    )[:3]
    bottom_3 = sorted(
        rated_dicts,
        key=lambda d: (d["avg_rate"], d["diff"], d["title"]),
    )[:3]
    biggest_disagreements_3 = sorted(
        rated_dicts,
        key=lambda d: (-d["diff"], -d["avg_rate"], d["title"]),
    )[:3]

    # Hidden gems & Overhyped (based on rated pairs with community_rate)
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

    # Crowd & Critics comparison (movies, series, all)
    rated_movies = [p for p in rated_pairs if p.media_type == "movie"]
    rated_series = [p for p in rated_pairs if p.media_type == "series"]
    crowd_and_critics = {
        "overall": _compute_crowd_group(rated_pairs),
        "movies": _compute_crowd_group(rated_movies),
        "series": _compute_crowd_group(rated_series),
    }

    # Favorites & comments on shared titles
    all_title_dicts = [_pair_to_dict(p) for p in filtered]
    favorites_a_count = sum(1 for p in filtered if p.favorite_a)
    favorites_b_count = sum(1 for p in filtered if p.favorite_b)
    shared_favorites = sorted(
        [d for d in all_title_dicts if d["favorite_a"] and d["favorite_b"]],
        key=lambda d: (-(d["avg_rate"] or 0.0), d["title"]),
    )

    # Eras & Decades
    years = [p.year for p in filtered if p.year is not None]
    avg_year = round(_mean([float(y) for y in years]), 1) if years else None
    with_year = [p for p in filtered if p.year is not None]
    oldest_pair = min(with_year, key=lambda p: (p.year, p.title)) if with_year else None  # type: ignore[arg-type]
    newest_pair = max(with_year, key=lambda p: (p.year, p.title)) if with_year else None  # type: ignore[arg-type]

    decade_acc: dict[int, list[WatchedPair]] = defaultdict(list)
    for p in with_year:
        dec = (p.year // 10) * 10  # type: ignore[operator]
        decade_acc[dec].append(p)
    decades = []
    for dec in sorted(decade_acc):
        items = decade_acc[dec]
        dec_rates = [
            (_normalize_rate(p.rate_a) + _normalize_rate(p.rate_b)) / 2.0  # type: ignore[operator]
            for p in items
            if _normalize_rate(p.rate_a) is not None and _normalize_rate(p.rate_b) is not None
        ]
        decades.append(
            {
                "decade": f"{dec}s",
                "year_start": dec,
                "count": len(items),
                "avg_rate": round(_mean(dec_rates), 2) if dec_rates else None,
            }
        )

    # Dynamics over time
    monthly_acc: dict[str, list[WatchedPair]] = defaultdict(list)
    for p in dated:
        key = p.watch_date.strftime("%Y-%m")  # type: ignore[union-attr]
        monthly_acc[key].append(p)

    monthly = []
    for month_key in sorted(monthly_acc):
        items = monthly_acc[month_key]
        m_scores = [
            (int(_normalize_rate(p.rate_a)), int(_normalize_rate(p.rate_b)))  # type: ignore[arg-type]
            for p in items
            if _normalize_rate(p.rate_a) is not None and _normalize_rate(p.rate_b) is not None
        ]
        monthly.append(
            {
                "month": month_key,
                "count": len(items),
                "agreement_pct": _agreement_pct(m_scores) if m_scores else None,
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

    all_titles = sorted(
        all_title_dicts,
        key=lambda d: (d["date"] or "", d["title"]),
        reverse=True,
    )

    if profile_ctx is not None:
        profiles = {
            "person_a": profile_ctx["person_a"],
            "person_b": profile_ctx["person_b"],
        }
        recommendations = profile_ctx["recommendations"]
    else:
        profiles = {
            "person_a": {
                "total_count": len(filtered),
                "movies_count": movies_count,
                "series_count": series_count,
                "shared_count": len(filtered),
                "coverage_pct": 100.0 if filtered else 0.0,
                "mean_all": mean_a if rated_pairs else None,
                "mean_solo": None,
                "mean_together": mean_a if rated_pairs else None,
                "solo_rated_count": 0,
            },
            "person_b": {
                "total_count": len(filtered),
                "movies_count": movies_count,
                "series_count": series_count,
                "shared_count": len(filtered),
                "coverage_pct": 100.0 if filtered else 0.0,
                "mean_all": mean_b if rated_pairs else None,
                "mean_solo": None,
                "mean_together": mean_b if rated_pairs else None,
                "solo_rated_count": 0,
            },
        }
        recommendations = {"for_a": [], "for_b": []}

    return {
        "meta": {
            "person_a": person_a,
            "person_b": person_b,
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
            "rated_count": len(rated_pairs),
            "agreement_pct": _agreement_pct(score_tuples),
            "pearson_r": _pearson(rates_a, rates_b),
            "person_a": {
                "name": person_a,
                "mean": mean_a,
                "std": std_a,
                "distribution": dist_a,
            },
            "person_b": {
                "name": person_b,
                "mean": mean_b,
                "std": std_b,
                "distribution": dist_b,
            },
            "bias": {
                "mean_diff": round(mean_a - mean_b, 2),
                "harsher_person": harsher_person,
                "harsher_by": harsher_by,
                "wider_spread_person": wider_spread_person,
            },
            "quadrants": quadrants,
        },
        "profiles": profiles,
        "crowd_and_critics": crowd_and_critics,
        "favorites": {
            "person_a_count": favorites_a_count,
            "person_b_count": favorites_b_count,
            "shared_count": len(shared_favorites),
            "shared": shared_favorites,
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
        },
        "dynamics": {
            "monthly": monthly,
            "record_month": record_month,
            "longest_gap_days": longest_gap_days,
        },
        "titles": all_titles,
    }
