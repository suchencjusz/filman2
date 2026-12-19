"""Has a title premiered yet? One rule for every place that proposes something to watch.

The premiere date comes from the Filmweb title page (the Polish date, or the world
one when there is no Polish date). Titles scraped before the date was stored, or
without any date on Filmweb, are judged by their year and number of ratings.
"""

from __future__ import annotations

from datetime import date


def parse_release_date(value) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def is_unreleased(release_date, year: int | None, community_votes: int | None, today: date | None = None) -> bool:
    """True when the title cannot be watched yet. Unknown data does not hide a title."""
    today = today or date.today()
    premiere = parse_release_date(release_date)
    if premiere is not None:
        return premiere > today
    if year is not None and year > today.year:
        return True
    # this year's (or undated) title that nobody has rated has most likely not premiered
    return community_votes == 0 and (year is None or year >= today.year)
