"""What ``/filmweb summary`` says about a crew: featured titles and the message text.

Pure functions over the payload of ``summary_service.compute_summary``, shared by
the PNG card and the Discord embed. No hikari and no network here.
"""

from __future__ import annotations

from typing import Any

from filman_server.database.release import is_unreleased

from .summary_service import filmweb_url

# A statement about a person needs at least this many ratings behind it.
MIN_RATED = 5
WATCH_NEXT_LIMIT = 3
FEATURED_LIMIT = 3


def plural(count: int, one: str, few: str, many: str) -> str:
    if count == 1:
        return one
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return few
    return many


def number(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def escape_markdown(text: Any) -> str:
    value = str(text or "")
    for char in ("\\", "_", "*", "~", "`", "|", "[", "]"):
        value = value.replace(char, "\\" + char)
    return value


def _date_pl(iso: str) -> str:
    year, month, day = str(iso)[:10].split("-")
    return f"{day}.{month}.{year}"


def range_label(meta: dict[str, Any]) -> str:
    if meta.get("period") == "last_year":
        return "Ostatni rok"
    date_from, date_to = meta.get("date_from"), meta.get("date_to")
    if date_from and date_to:
        return f"Od {_date_pl(date_from)} do {_date_pl(date_to)}"
    if date_from:
        return f"Od {_date_pl(date_from)}"
    if date_to:
        return f"Do {_date_pl(date_to)}"
    return "Cały okres"


def featured_titles(summary: dict[str, Any]) -> list[tuple[dict[str, Any], str]]:
    """Up to three titles with an honest reason each: best, biggest gap, hidden gem, runners-up."""
    extremes = summary.get("extremes") or {}
    featured: list[tuple[dict[str, Any], str]] = []
    seen: set[Any] = set()

    def add(item: dict[str, Any] | None, kind: str) -> bool:
        if not item or len(featured) >= FEATURED_LIMIT:
            return False
        key = (item.get("type"), item.get("id"), item.get("title"))
        if key in seen:
            return False
        seen.add(key)
        featured.append((item, kind))
        return True

    top = extremes.get("top_3") or []
    add(top[0] if top else None, "top")
    for item in extremes.get("biggest_disagreements_3") or []:
        if (item.get("spread") or 0) > 0 and add(item, "disagreement"):
            break
    for item in extremes.get("hidden_gems") or []:
        if add(item, "gem"):
            break
    for item in top[1:]:
        add(item, "runner_up")
    for item in summary.get("titles") or []:
        add(item, "shared")
    return featured


def _single_best(values: dict[str, float], *, lowest: bool = False) -> tuple[str, float] | None:
    """The one person with the extreme value; None on a tie or with nobody to compare to."""
    if len(values) < 2:
        return None
    best = min(values.values()) if lowest else max(values.values())
    holders = [name for name, value in values.items() if value == best]
    return (holders[0], best) if len(holders) == 1 else None


def highlights(summary: dict[str, Any]) -> list[str]:
    """Neutral one-liners about who is who; only those the data really supports."""
    users = [str(u) for u in (summary.get("meta") or {}).get("participants") or []]
    profiles = summary.get("profiles") or {}
    ratings = summary.get("ratings") or {}
    lines: list[str] = []

    if (ratings.get("rated_count") or 0) >= MIN_RATED:
        means = {
            u: round(profiles[u]["mean_together"], 1)
            for u in users
            if (profiles.get(u) or {}).get("mean_together") is not None
        }
        harshest = _single_best(means, lowest=True)
        if harshest:
            lines.append(f"Najsurowsze oceny: **{escape_markdown(harshest[0])}** (średnio {number(harshest[1])})")

    visits = {u: (profiles.get(u) or {}).get("cinema_count") or 0 for u in users}
    cinema = _single_best(visits)
    if cinema and cinema[1]:
        count = int(cinema[1])
        lines.append(
            f"Najczęściej w kinie: **{escape_markdown(cinema[0])}** ({count} {plural(count, 'raz', 'razy', 'razy')})"
        )

    if len(users) >= 3:
        # the percentage only picks the pair; it is not printed
        pairs = {
            (pair["user_a"], pair["user_b"]): round(pair["agreement_pct"])
            for pair in ratings.get("pairwise") or []
            if (pair.get("rated_count") or 0) >= MIN_RATED
        }
        closest = _single_best(pairs)
        if closest:
            (first, second), _ = closest
            lines.append(f"Najbliższe gusta: **{escape_markdown(first)}** i **{escape_markdown(second)}**")

    crowd = (summary.get("crowd_and_critics") or {}).get("overall") or {}
    if (crowd.get("count") or 0) >= MIN_RATED:
        distances = {
            u: round(value["mad_vs_community"], 1)
            for u, value in (crowd.get("by_user") or {}).items()
            if value.get("mad_vs_community") is not None
        }
        farthest = _single_best(distances)
        if farthest:
            lines.append(
                f"Najdalej od ocen społeczności: **{escape_markdown(farthest[0])}** "
                f"(średnio o {number(farthest[1])} pkt)"
            )
    return lines


def watch_next(summary: dict[str, Any], limit: int = WATCH_NEXT_LIMIT) -> list[dict[str, Any]]:
    """Titles on every watchlist that are out and that nobody in the crew has seen."""
    watched = {
        (item.get("type"), item.get("id"))
        for item in (summary.get("dataset") or {}).get("items") or []
        if item.get("by_user")
    }
    candidates = [
        item
        for item in (summary.get("watchlist") or {}).get("shared") or []
        if (item.get("type"), item.get("id")) not in watched
        and not is_unreleased(item.get("release_date"), item.get("year"), item.get("community_votes"))
    ]

    def rank(item: dict[str, Any]):
        priorities = [p["priority"] for p in (item.get("by_user") or {}).values() if p.get("priority") is not None]
        priority = sum(priorities) / len(priorities) if priorities else 0
        return (-priority, -(item.get("community_rate") or 0), item.get("title") or "")

    return sorted(candidates, key=rank)[:limit]


def _title_link(item: dict[str, Any]) -> str:
    url = filmweb_url(item.get("type") or "movie", item.get("title") or "", item.get("year"), item["id"])
    year = f" ({item['year']})" if item.get("year") else ""
    rate = f" · ★ {number(item['community_rate'])}" if item.get("community_rate") else ""
    return f"[{escape_markdown(item.get('title'))}]({url}){year}{rate}"


def message_parts(summary: dict[str, Any]) -> dict[str, Any]:
    """Title, description and fields of the Discord embed."""
    users = [str(u) for u in (summary.get("meta") or {}).get("participants") or []]
    basics = summary.get("basics") or {}
    total = int(basics.get("total_count") or 0)
    movies = int(basics.get("movies_count") or 0)
    series = int(basics.get("series_count") or 0)

    description = (
        f"{range_label(summary.get('meta') or {})} · **{total}** "
        f"{plural(total, 'wspólny tytuł', 'wspólne tytuły', 'wspólnych tytułów')} "
        f"({movies} {plural(movies, 'film', 'filmy', 'filmów')}, {series} {plural(series, 'serial', 'seriale', 'seriali')})\n"
        "Pełny, interaktywny raport jest w załączonym pliku HTML."
    )

    fields: list[tuple[str, str]] = []
    lines = highlights(summary)
    if lines:
        fields.append(("🏅 Wyróżnienia", "\n".join(lines)))
    upcoming = watch_next(summary)
    if upcoming:
        fields.append(("🍿 Do obejrzenia razem", "\n".join(_title_link(item) for item in upcoming)))
    profiles = summary.get("profiles") or {}
    totals = [
        f"{escape_markdown(u)}: **{profiles[u].get('total_count', 0)}**" for u in users if profiles.get(u)
    ]
    if totals:
        fields.append(("📚 Wszystkie seanse (nie tylko wspólne)", " · ".join(totals)))

    title = "🎬 " + " × ".join(escape_markdown(u) for u in users)
    return {
        "title": title if len(title) <= 256 else title[:253] + "...",
        "description": description,
        "fields": [(name, value[:1024]) for name, value in fields],
    }
