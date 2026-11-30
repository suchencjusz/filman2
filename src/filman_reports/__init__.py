"""Reusable Filmweb reporting package (analytics, HTML/PNG exporters)."""

from .summary_service import (
    UserWatchEntry,
    WatchedItem,
    WatchedPair,
    WatchedPairsResult,
    build_poster_url,
    compute_summary,
    filter_pairs,
    group_from_exports,
    list_people,
    load_watched_group,
    load_watched_pairs,
    pairs_from_exports,
)

__all__ = [
    "UserWatchEntry",
    "WatchedItem",
    "WatchedPair",
    "WatchedPairsResult",
    "build_poster_url",
    "compute_summary",
    "filter_pairs",
    "group_from_exports",
    "list_people",
    "load_watched_group",
    "load_watched_pairs",
    "pairs_from_exports",
]
