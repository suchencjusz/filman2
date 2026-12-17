"""Pure logic for the local ``/filmweb pick`` watchlist draw command.

The module deliberately does not import hikari or lightbulb so the selection
rules can be unit tested in a lightweight virtual environment.  It works on
plain dictionaries returned by the local ``filman_server`` API and never talks
to Filmweb directly.
"""

from __future__ import annotations

import random
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from filman_reports.summary_service import build_poster_url

MENTION_RE = re.compile(r"^<@!?(\d+)>$")
AT_ID_RE = re.compile(r"^@(\d+)$")

TYPE_FILTERS: dict[str, str | None] = {
    "wszystkie": None,
    "wszystko": None,
    "all": None,
    "filmy": "movie",
    "film": "movie",
    "movies": "movie",
    "movie": "movie",
    "seriale": "series",
    "serial": "series",
    "series": "series",
}

COMMON_GENRES = (
    "Akcja",
    "Animacja",
    "Biograficzny",
    "Dokument",
    "Dramat",
    "Familijny",
    "Fantasy",
    "Historyczny",
    "Horror",
    "Komedia",
    "Kryminał",
    "Muzyczny",
    "Przygodowy",
    "Romans",
    "Sci-Fi",
    "Sport",
    "Thriller",
    "Wojenny",
)


class WatchlistPickError(ValueError):
    """User-facing error raised by the watchlist pick logic."""


@dataclass(frozen=True)
class WatchlistEntry:
    """One title from a participant's local watchlist."""

    id: int
    title: str
    media_type: str
    year: int | None = None
    duration_minutes: int | None = None
    genres: tuple[str, ...] = ()
    poster_url: str | None = None
    community_rate: float | None = None
    synopsis: str | None = None
    priority: int | None = None


@dataclass
class ParticipantWatchlist:
    """Local watchlist + already watched titles for one participant."""

    login: str
    discord_id: int | None = None
    display_name: str | None = None
    items: list[WatchlistEntry] = field(default_factory=list)
    watched: set[tuple[str, int]] = field(default_factory=set)


@dataclass(frozen=True)
class PickCandidate:
    """A watchlist title aggregated across all selected participants."""

    id: int
    title: str
    media_type: str
    year: int | None
    duration_minutes: int | None
    genres: tuple[str, ...]
    poster_url: str | None
    community_rate: float | None
    synopsis: str | None
    matched_genres: tuple[str, ...]
    coverage: int
    total: int
    users: tuple[tuple[str, int | None], ...]
    priority_sum: int
    priority_avg: float

    @property
    def coverage_text(self) -> str:
        return f"{self.coverage}/{self.total} osób"

    @property
    def coverage_pct(self) -> float:
        return round((self.coverage / self.total) * 100.0, 1) if self.total else 0.0

    @property
    def genre_match_count(self) -> int:
        return len(self.matched_genres)

    @property
    def url(self) -> str:
        return filmweb_url(self.media_type, self.title, self.year, self.id)


def _as_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    try:
        result = float(value) if value is not None else None
    except (TypeError, ValueError):
        return None
    return result if result is not None and result > 0 else None


def _normalize_media_type(value: Any) -> str:
    raw = str(value or "film").strip().lower()
    return "series" if raw in {"serial", "series", "tv", "show", "seriale"} else "movie"


def _as_priority(value: Any) -> int | None:
    priority = _as_int(value)
    if priority is None:
        return None
    return max(1, min(5, priority))


def _genres_from_tags(tags: Any) -> tuple[str, ...]:
    """Extract genre names from grouped or flat Filmweb tag payloads."""
    names: list[str] = []
    if isinstance(tags, dict):
        values = tags.get("genres")
        if isinstance(values, (list, tuple)):
            for value in values:
                if isinstance(value, dict):
                    value = value.get("name")
                if value:
                    names.append(str(value))
        elif values:
            names.append(str(values))
        return tuple(dict.fromkeys(names))
    if isinstance(tags, (list, tuple)):
        for tag in tags:
            if isinstance(tag, str):
                names.append(tag)
                continue
            if not isinstance(tag, dict):
                continue
            tag_type = str(tag.get("type") or tag.get("kind") or "").lower()
            if tag_type not in {"genre", "genres"}:
                continue
            name = tag.get("name")
            if isinstance(name, dict):
                name = name.get("name") or name.get("text")
            if name:
                names.append(str(name))
    return tuple(dict.fromkeys(names))


def _media_from_watchlist_payload(item: dict[str, Any]) -> dict[str, Any]:
    media = item.get("media") if isinstance(item.get("media"), dict) else item
    return media if isinstance(media, dict) else {}


def watchlist_from_export(
    payload: dict[str, Any],
    login: str,
    discord_id: int | None = None,
    display_name: str | None = None,
) -> ParticipantWatchlist:
    """Build a participant's local watchlist from the server export payload."""
    participant = ParticipantWatchlist(login=login, discord_id=discord_id, display_name=display_name)
    raw_watchlist = payload.get("watchlist") or []
    if isinstance(raw_watchlist, dict):
        raw_watchlist = raw_watchlist.get("items") or []
    for raw in raw_watchlist if isinstance(raw_watchlist, list) else []:
        if not isinstance(raw, dict):
            continue
        media_id = _as_int(raw.get("id") or raw.get("id_media"))
        if media_id is None:
            continue
        media_type = _normalize_media_type(raw.get("media_type") or raw.get("type"))
        participant.items.append(
            WatchlistEntry(
                id=media_id,
                title=str(raw.get("title") or "(brak tytułu)"),
                media_type=media_type,
                year=_as_int(raw.get("year")),
                duration_minutes=_as_int(raw.get("duration") or raw.get("duration_minutes")),
                genres=_genres_from_tags(raw.get("tags")),
                poster_url=build_poster_url(raw.get("poster_url")),
                community_rate=_as_float(raw.get("community_rate")),
                synopsis=str(raw.get("synopsis") or "").strip() or None,
                priority=_as_priority(raw.get("priority")),
            )
        )

    for raw in payload.get("items") or []:
        if not isinstance(raw, dict):
            continue
        media_id = _as_int(raw.get("id") or raw.get("id_media"))
        if media_id is None:
            continue
        participant.watched.add((_normalize_media_type(raw.get("type") or raw.get("media_type")), media_id))
    for key in ("movies", "series"):
        for raw in payload.get(key) or []:
            if not isinstance(raw, dict):
                continue
            media_id = _as_int(raw.get("id") or raw.get("id_media"))
            if media_id is not None:
                participant.watched.add(
                    (_normalize_media_type(raw.get("type") or raw.get("media_type") or key), media_id)
                )
    return participant


def watchlist_from_watchlist_rows(
    rows: Iterable[dict[str, Any]],
    login: str,
    discord_id: int | None = None,
    display_name: str | None = None,
) -> ParticipantWatchlist:
    """Build a participant from ``GET /filmweb/watchlist/{filmweb_id}`` rows."""
    participant = ParticipantWatchlist(login=login, discord_id=discord_id, display_name=display_name)
    for row in rows:
        if not isinstance(row, dict):
            continue
        media = _media_from_watchlist_payload(row)
        media_id = _as_int(row.get("id_media") or media.get("id") or row.get("id"))
        if media_id is None:
            continue
        media_type = _normalize_media_type(media.get("media_type") or row.get("media_type") or row.get("type"))
        participant.items.append(
            WatchlistEntry(
                id=media_id,
                title=str(media.get("title") or row.get("title") or "(brak tytułu)"),
                media_type=media_type,
                year=_as_int(media.get("year") or row.get("year")),
                duration_minutes=_as_int(media.get("duration") or row.get("duration")),
                genres=_genres_from_tags(media.get("tags") or row.get("tags")),
                poster_url=build_poster_url(media.get("poster_url") or row.get("poster_url")),
                community_rate=_as_float(media.get("community_rate") or row.get("community_rate")),
                synopsis=str(media.get("synopsis") or row.get("synopsis") or "").strip() or None,
                priority=_as_priority(row.get("priority")),
            )
        )
    return participant
def _mapping_lookup(mappings: Sequence[dict[str, Any]]) -> tuple[dict[int, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_discord: dict[int, dict[str, Any]] = {}
    by_login: dict[str, dict[str, Any]] = {}
    for mapping in mappings:
        discord_id = _as_int(mapping.get("discord_id"))
        login = str(mapping.get("filmweb_id") or "").strip()
        if discord_id is not None:
            by_discord[discord_id] = mapping
        if login:
            by_login[login.casefold()] = mapping
    return by_discord, by_login


def _resolve_reference(
    raw: str,
    by_discord: dict[int, dict[str, Any]],
    by_login: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    value = str(raw or "").strip()
    if not value:
        return None
    mention = MENTION_RE.match(value) or AT_ID_RE.match(value)
    if mention:
        return by_discord.get(int(mention.group(1)))
    return by_login.get(value.casefold())


def resolve_participants(
    author_discord_id: int,
    requested: Sequence[str | None],
    mappings: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Resolve the command author + optional mentions/logins to DB mappings.

    The author is always the first participant.  Selecting the author again is
    rejected with a user-facing :class:`WatchlistPickError`.
    """
    by_discord, by_login = _mapping_lookup(mappings)
    author = by_discord.get(int(author_discord_id))
    if author is None:
        raise WatchlistPickError("Nie znaleziono Twojego konta Filmweb. Najpierw użyj `/filmweb me`.")

    resolved: list[dict[str, Any]] = [author]
    seen_logins = {str(author.get("filmweb_id")).casefold()}
    for raw in requested:
        if raw is None or not str(raw).strip():
            continue
        mapping = _resolve_reference(str(raw), by_discord, by_login)
        if mapping is None:
            raise WatchlistPickError(f"Nie znaleziono użytkownika `{str(raw).strip()}` w lokalnej bazie.")
        discord_id = _as_int(mapping.get("discord_id"))
        login = str(mapping.get("filmweb_id") or "")
        if discord_id == int(author_discord_id) or login.casefold() == str(author.get("filmweb_id")).casefold():
            raise WatchlistPickError("Nie możesz wybrać samego siebie — jesteś już dodany automatycznie.")
        normalized = login.casefold()
        if normalized in seen_logins:
            continue
        seen_logins.add(normalized)
        resolved.append(mapping)
    return resolved


def build_user_autocomplete(
    mappings: Sequence[dict[str, Any]],
    query: str | None = None,
    limit: int = 25,
) -> list[dict[str, str]]:
    """Return autocomplete choices for the ``user_1..user_4`` options."""
    needle = str(query or "").strip().casefold()
    choices: list[dict[str, str]] = []
    for mapping in mappings:
        login = str(mapping.get("filmweb_id") or "").strip()
        if not login:
            continue
        discord_id = _as_int(mapping.get("discord_id"))
        name = f"{login} · @{discord_id}" if discord_id is not None else login
        haystack = f"{login} {discord_id or ''}".casefold()
        if needle and needle not in haystack:
            continue
        choices.append({"name": name[:100], "value": login[:100]})
        if len(choices) >= limit:
            break
    return choices


def build_genre_autocomplete(
    genres: Iterable[str],
    query: str | None = None,
    limit: int = 25,
) -> list[dict[str, str]]:
    """Return genre autocomplete choices, falling back to a common list."""
    raw = str(query or "")
    last_comma = raw.rfind(",")
    prefix = raw[:last_comma].strip() if last_comma >= 0 else ""
    needle = raw[last_comma + 1 :].strip().casefold()
    selected = {part.strip().casefold() for part in prefix.split(",") if part.strip()}
    source = [str(genre) for genre in genres if str(genre).strip()]
    if not source:
        source = list(COMMON_GENRES)
    choices: list[dict[str, str]] = []
    for genre in sorted(dict.fromkeys(source), key=str.casefold):
        if needle and needle not in genre.casefold():
            continue
        if genre.casefold() in selected:
            continue
        value = f"{prefix}, {genre}" if prefix else genre
        choices.append({"name": genre[:100], "value": value[:100]})
        if len(choices) >= limit:
            break
    return choices


def required_coverage(min_osob: int | None, participants: int) -> int:
    """Translate the optional ``min_osob`` filter into a required coverage."""
    if participants <= 0:
        return 0
    if min_osob is None:
        return participants
    try:
        value = int(min_osob)
    except (TypeError, ValueError):
        return participants
    if value > participants:
        return participants
    return max(1, value)


def _type_matches(media_type: str, typ: str | None) -> bool:
    wanted = TYPE_FILTERS.get(str(typ or "").strip().casefold())
    return wanted is None or media_type == wanted


def parse_genre_filter(gatunek: str | None) -> tuple[str, ...]:
    """Split the comma-separated genre filter, preserving order."""
    return tuple(
        dict.fromkeys(
            part.strip() for part in str(gatunek or "").split(",") if part.strip()
        )
    )


def matched_genres(genres: Sequence[str], gatunek: str | None) -> tuple[str, ...]:
    """Return selected genres present in the title, preserving filter order."""
    wanted = parse_genre_filter(gatunek)
    if not wanted:
        return ()
    available = {genre.casefold(): genre for genre in genres}
    return tuple(genre for genre in wanted if genre.casefold() in available)


def pick_candidates(
    participants: Sequence[ParticipantWatchlist],
    min_osob: int | None = None,
    typ: str | None = None,
    gatunek: str | None = None,
    max_czas_min: int | None = None,
    limit: int = 3,
    rng: random.Random | None = None,
    exclude_ids: Iterable[int] | None = None,
) -> list[PickCandidate]:
    """Aggregate local watchlists and return the best shared propositions.

    Titles already watched by *any* selected participant are removed.  A title
    must be present on at least ``min_osob`` watchlists (all participants when
    the option is omitted or larger than the group size).  Ranking is by list
    coverage, then average/sum of priorities; ties are lightly shuffled so
    repeated calls feel fresh.
    """
    if not participants:
        return []
    required = required_coverage(min_osob, len(participants))
    excluded = {int(value) for value in (exclude_ids or [])}
    merged: dict[tuple[str, int], dict[str, Any]] = {}

    for participant in participants:
        for item in participant.items:
            if item.id in excluded:
                continue
            key = (item.media_type, item.id)
            entry = merged.get(key)
            if entry is None:
                entry = {"item": item, "users": []}
                merged[key] = entry
            entry["users"].append((participant.login, item.priority))

    candidates: list[PickCandidate] = []
    for (media_type, media_id), entry in merged.items():
        item: WatchlistEntry = entry["item"]
        users: list[tuple[str, int | None]] = entry["users"]
        coverage = len(users)
        if coverage < required:
            continue
        if any((media_type, media_id) in participant.watched for participant in participants):
            continue
        if not _type_matches(media_type, typ):
            continue
        matched = matched_genres(item.genres, gatunek)
        if parse_genre_filter(gatunek) and not matched:
            continue
        if max_czas_min is not None and (item.duration_minutes is None or item.duration_minutes > max_czas_min):
            continue
        priorities = [priority for _, priority in users if priority is not None]
        priority_sum = sum(priorities)
        priority_avg = round(priority_sum / len(priorities), 2) if priorities else 0.0
        candidates.append(
            PickCandidate(
                id=item.id,
                title=item.title,
                media_type=media_type,
                year=item.year,
                duration_minutes=item.duration_minutes,
                genres=item.genres,
                poster_url=item.poster_url,
                community_rate=item.community_rate,
                synopsis=item.synopsis,
                matched_genres=matched,
                coverage=coverage,
                total=len(participants),
                users=tuple(users),
                priority_sum=priority_sum,
                priority_avg=priority_avg,
            )
        )

    randomizer = rng or random.Random()
    randomizer.shuffle(candidates)
    candidates.sort(
        key=lambda candidate: (
            -candidate.coverage,
            -candidate.genre_match_count,
            -candidate.priority_avg,
            -candidate.priority_sum,
            -(candidate.community_rate or 0.0),
        )
    )
    return candidates[: max(1, limit)]


def slugify(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return text or "x"


def filmweb_url(media_type: str, title: str, year: int | None, media_id: int) -> str:
    kind = "serial" if media_type == "series" else "film"
    return f"https://www.filmweb.pl/{kind}/{slugify(title)}-{year or 2000}-{media_id}"


__all__ = [
    "COMMON_GENRES",
    "ParticipantWatchlist",
    "PickCandidate",
    "WatchlistEntry",
    "WatchlistPickError",
    "build_genre_autocomplete",
    "build_user_autocomplete",
    "filmweb_url",
    "matched_genres",
    "parse_genre_filter",
    "pick_candidates",
    "required_coverage",
    "resolve_participants",
    "slugify",
    "watchlist_from_export",
    "watchlist_from_watchlist_rows",
]
