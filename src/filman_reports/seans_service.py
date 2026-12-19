"""Data for the ``/filmweb seans`` picker: what the crew could watch together tonight.

The picker is a standalone HTML file, so everything the page needs is computed
here once and embedded as JSON: the union of the participants' watchlists
(candidates), who wants each title and who already saw it, plus the genre and
country vocabularies for the filters. Filtering, scoring and drawing happen in
the browser, which is why this module only normalises and merges.

It works on the export payloads of ``GET /filmweb/user/watched/export`` and
never talks to Filmweb or the database.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from filman_server.database.release import is_unreleased

from .summary_service import (
    _as_int,
    _default_tags,
    _media_kind,
    _normalize_float_rate,
    _normalize_rate,
    _parse_date,
    build_poster_url,
    filmweb_url,
)

SEANS_VERSION = "1.2"
SYNOPSIS_MAX_CHARS = 320
# Filmweb "want to see" levels are small integers; used to normalise priority.
DEFAULT_MAX_PRIORITY = 3
MAX_DIRECTORS = 3
MAX_ACTORS = 4


def _short(text: Any, limit: int) -> str | None:
    value = " ".join(str(text or "").split())
    if not value:
        return None
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _names(tags: dict[str, Any], bucket: str, limit: int | None = None) -> list[str]:
    values = [str(name) for name in (tags.get(bucket) or []) if name]
    return values[:limit] if limit is not None else values


def _watched_rates(export_payload: dict[str, Any]) -> dict[tuple[str, int], int | None]:
    """Map ``(kind, media_id)`` -> the user's rating (None when seen but unrated)."""
    watched: dict[tuple[str, int], int | None] = {}
    for key, fallback_kind in (("movies", "movie"), ("series", "series")):
        for raw in export_payload.get(key) or []:
            if not isinstance(raw, dict):
                continue
            media_id = _as_int(raw.get("id"))
            if media_id is None:
                continue
            kind = _media_kind(raw.get("media_type") or raw.get("type") or fallback_kind)
            rate = _normalize_rate(raw.get("user_rate") if raw.get("user_rate") is not None else raw.get("rate"))
            watched[(kind, media_id)] = rate
    return watched


def _taste_profile(export_payload: dict[str, Any]) -> dict[str, Any]:
    """How a person rates, overall and per genre, from their own watched titles.

    Used by the page to warn "this genre usually gets a low score from X" and
    to forecast ratings. ``genres`` maps a name to ``[mean, rated_count]``.
    Unrated titles carry no taste information and are ignored.
    """
    sums: dict[str, list[int]] = {}
    total = rated = 0
    for key in ("movies", "series"):
        for raw in export_payload.get(key) or []:
            if not isinstance(raw, dict):
                continue
            rate = _normalize_rate(raw.get("user_rate") if raw.get("user_rate") is not None else raw.get("rate"))
            if rate is None:
                continue
            total += rate
            rated += 1
            for genre in set(_names(_default_tags(raw.get("tags") or []), "genres")):
                bucket = sums.setdefault(genre, [0, 0])
                bucket[0] += rate
                bucket[1] += 1
    return {
        "overall": round(total / rated, 2) if rated else None,
        "rated": rated,
        "genres": {genre: [round(s / n, 2), n] for genre, (s, n) in sums.items()},
    }


def _fresh_candidate(kind: str, media_id: int, raw: dict[str, Any]) -> dict[str, Any]:
    tags = _default_tags(raw.get("tags") or [])
    title = str(raw.get("title") or "").strip() or "(brak tytułu)"
    year = _as_int(raw.get("year"))
    return {
        "id": media_id,
        "type": kind,
        "title": title,
        "original_title": str(raw.get("original_title") or "").strip() or None,
        "year": year,
        "end_year": _as_int(raw.get("other_year") if raw.get("other_year") is not None else raw.get("end_year")),
        "release_date": raw.get("release_date") or None,
        "duration": _as_int(raw.get("duration") if raw.get("duration") is not None else raw.get("duration_minutes")),
        "seasons": _as_int(raw.get("seasons_count")),
        "episodes": _as_int(raw.get("episodes_count")),
        "genres": _names(tags, "genres"),
        "countries": _names(tags, "countries"),
        "directors": _names(tags, "directors", MAX_DIRECTORS),
        "actors": _names(tags, "actors", MAX_ACTORS),
        "community_rate": _normalize_float_rate(raw.get("community_rate")),
        "community_votes": _as_int(raw.get("community_votes")),
        "critics_rate": _normalize_float_rate(raw.get("critics_rate")),
        "want_to_see": _as_int(raw.get("want_to_see_count")),
        "poster_url": build_poster_url(raw.get("poster_url")),
        "synopsis": _short(raw.get("synopsis"), SYNOPSIS_MAX_CHARS),
        "url": filmweb_url(kind, title, year, media_id),
        "wanted_by": [],
        "seen_by": [],
    }


def _fill_gaps(candidate: dict[str, Any], raw: dict[str, Any]) -> None:
    """Metadata may be missing on one user's row but present on another's."""
    fresh = _fresh_candidate(candidate["type"], candidate["id"], raw)
    for field, value in fresh.items():
        if field in {"wanted_by", "seen_by", "id", "type", "url"}:
            continue
        current = candidate.get(field)
        if current in (None, "", []) or current == "(brak tytułu)":
            if value not in (None, "", []) and value != "(brak tytułu)":
                candidate[field] = value
    candidate["url"] = filmweb_url(candidate["type"], candidate["title"], candidate["year"], candidate["id"])


def _vocabulary(candidates: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    for candidate in candidates:
        counts.update(set(candidate[field]))  # once per title, even if a name repeats
    return [
        {"name": name, "count": count}
        for name, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0].casefold()))
    ]


def build_seans_data(
    exports: dict[str, dict[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Merge the participants' watchlists into the payload embedded in the picker.

    ``exports`` maps a display label to that person's export payload. A title is a
    candidate when it is on at least one watchlist. ``wanted_by`` lists who has it
    (with the Filmweb priority and the date it was added); ``seen_by`` lists
    participants who already watched it and what they rated it, so the page can
    hide repeats or promote highly rated ones as recommendations.
    """
    users = list(exports)
    watched = {user: _watched_rates(exports[user]) for user in users}

    merged: dict[tuple[str, int], dict[str, Any]] = {}
    watchlist_counts: dict[str, int] = {}
    max_priority = DEFAULT_MAX_PRIORITY

    for user in users:
        raw_watchlist = exports[user].get("watchlist") or []
        if isinstance(raw_watchlist, dict):
            raw_watchlist = raw_watchlist.get("items") or raw_watchlist.get("watchlist") or []
        count = 0
        for raw in raw_watchlist:
            if not isinstance(raw, dict):
                continue
            media_id = _as_int(raw.get("id") if raw.get("id") is not None else raw.get("id_media"))
            if media_id is None:
                continue
            kind = _media_kind(raw.get("media_type") or raw.get("type"))
            key = (kind, media_id)
            candidate = merged.get(key)
            if candidate is None:
                candidate = merged[key] = _fresh_candidate(kind, media_id, raw)
            else:
                _fill_gaps(candidate, raw)

            if any(entry["user"] == user for entry in candidate["wanted_by"]):
                continue  # the same title twice on one list
            count += 1
            priority = _as_int(raw.get("priority"))
            if priority is not None:
                priority = max(1, priority)
                max_priority = max(max_priority, priority)
            added = _parse_date(raw.get("date") or raw.get("date_added"))
            candidate["wanted_by"].append(
                {"user": user, "priority": priority, "since": added.isoformat() if added else None}
            )
        watchlist_counts[user] = count

    for (kind, media_id), candidate in merged.items():
        for user in users:
            if (kind, media_id) in watched[user]:
                candidate["seen_by"].append({"user": user, "rate": watched[user][(kind, media_id)]})

    now = now or datetime.now()
    for candidate in merged.values():
        candidate["unreleased"] = is_unreleased(
            candidate["release_date"], candidate["year"], candidate["community_votes"], now.date()
        )

    candidates = sorted(merged.values(), key=lambda c: (c["title"].casefold(), c["id"]))
    generated = now.isoformat(timespec="seconds")
    return {
        "meta": {
            "participants": users,
            "generated_at": generated,
            "version": SEANS_VERSION,
            "watchlist_counts": watchlist_counts,
            "max_priority": max_priority,
            "candidate_count": len(candidates),
        },
        "candidates": candidates,
        "genres": _vocabulary(candidates, "genres"),
        "countries": _vocabulary(candidates, "countries"),
        "taste": {user: _taste_profile(exports[user]) for user in users},
    }


def summarize_seans(data: dict[str, Any], top_genres: int = 5) -> dict[str, Any]:
    """Headline numbers for the Discord message that accompanies the picker file."""
    candidates = data.get("candidates") or []
    participants = (data.get("meta") or {}).get("participants") or []
    everyone = len(participants)
    return {
        "total": len(candidates),
        "movies": sum(1 for c in candidates if c["type"] == "movie"),
        "series": sum(1 for c in candidates if c["type"] == "series"),
        # on every participant's list (only meaningful with 2+ people)
        "shared_by_all": sum(1 for c in candidates if everyone > 1 and len(c["wanted_by"]) == everyone),
        # somebody already watched them, so the page hides them unless asked
        "already_seen": sum(1 for c in candidates if c["seen_by"]),
        "unreleased": sum(1 for c in candidates if c["unreleased"]),
        "top_genres": [(g["name"], g["count"]) for g in (data.get("genres") or [])[:top_genres]],
    }
