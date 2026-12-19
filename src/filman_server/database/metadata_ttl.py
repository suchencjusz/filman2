"""How long scraped title metadata stays fresh.

One rule for both sides: the server queues stale titles with it and the crawler
skips the Filmweb requests for fresh ones. New releases change often (rating,
vote count, poster, episodes), older titles barely move.
"""

from __future__ import annotations

from datetime import datetime, timedelta

NEW_RELEASE_TTL = timedelta(days=7)
OLDER_TITLE_TTL = timedelta(days=30)


def first_new_release_year(now: datetime) -> int:
    """Titles from this year on count as new: this calendar year and the previous one."""
    return now.year - 1


def metadata_ttl(year: int | None, end_year: int | None, now: datetime) -> timedelta:
    """TTL of one title; an unknown year counts as new."""
    latest = max((value for value in (year, end_year) if value is not None), default=None)
    if latest is None or latest >= first_new_release_year(now):
        return NEW_RELEASE_TTL
    return OLDER_TITLE_TTL
