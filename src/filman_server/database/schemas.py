from datetime import date, datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

#
# USER
#

#
# lesson nr 1 - crud.py should not exist, queries should be in schemas.py....


class User(BaseModel):
    id: int
    discord_id: int
    model_config = ConfigDict(from_attributes=True)


class UserCreate(BaseModel):
    discord_id: int
    model_config = ConfigDict(from_attributes=True)


class UserPreferences(BaseModel):
    id: int
    model_config = ConfigDict(from_attributes=True)


#
# MAPPINGS
#
class FilmWebUserMapping(BaseModel):
    id: int
    user_id: int
    filmweb_id: str
    model_config = ConfigDict(from_attributes=True)


class FilmWebUserMappingCreate(BaseModel):
    user_id: int
    filmweb_id: str
    model_config = ConfigDict(from_attributes=True)


class FilmWebUserMappingPublic(BaseModel):
    """Mapping exposed to local Discord autocomplete helpers."""

    user_id: int
    discord_id: int | None = None
    filmweb_id: str
    model_config = ConfigDict(from_attributes=True)


# class UserPreferencesCreate(BaseModel):
#     discord_color: str

#     class Config:
#         orm_mode = True


#
# DISCORD
#


class DiscordGuilds(BaseModel):
    id: int
    discord_guild_id: int
    discord_channel_id: int
    model_config = ConfigDict(from_attributes=True)


class DiscordGuildsCreate(BaseModel):
    discord_guild_id: int
    discord_channel_id: int
    model_config = ConfigDict(from_attributes=True)


class DiscordDestinations(BaseModel):
    user_id: int
    discord_guild_id: int
    model_config = ConfigDict(from_attributes=True)


class DiscordDestinationsCreate(BaseModel):
    user_id: int
    discord_guild_id: int
    model_config = ConfigDict(from_attributes=True)


#
# LETTERBOXD
#


class LetterboxdUserMapping(BaseModel):
    letterboxd_id: str
    user_id: int
    model_config = ConfigDict(from_attributes=True)


#
# FILMWEB MEDIA, TAGS, WATCHED, WATCHLIST
#


class FilmWebTagBase(BaseModel):
    type: str
    external_id: int | None = None
    name: str
    model_config = ConfigDict(from_attributes=True)


class FilmWebTag(FilmWebTagBase):
    id: int


class FilmWebMediaBase(BaseModel):
    id: int
    media_type: str = "film"
    sub_type: str | None = None
    title: str | None = None
    original_title: str | None = None
    international_title: str | None = None
    year: int | None = None
    end_year: int | None = None
    release_date: date | None = None
    duration: int | None = None
    episodes_count: int | None = None
    seasons_count: int | None = None
    poster_url: str | None = None
    cover_url: str | None = None
    synopsis: str | None = None
    site_recommends: bool = False
    community_rate: float | None = None
    community_votes: int | None = None
    want_to_see_count: int | None = None
    votes_distribution: Any | None = None
    critics_rate: float | None = None
    critics_votes: int | None = None
    metadata_updated_at: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class FilmWebMediaCreate(FilmWebMediaBase):
    tags: list[FilmWebTagBase] = Field(default_factory=list)


class FilmWebMedia(FilmWebMediaBase):
    tags: list[FilmWebTag] = Field(default_factory=list)


class FilmWebUserWatchedCreate(BaseModel):
    id_media: int
    filmweb_id: str
    media_type: str = "film"
    title: str | None = None
    year: int | None = None
    end_year: int | None = None
    poster_url: str | None = None
    date: datetime | None = None
    rate: int | None = None
    comment: str | None = None
    favorite: bool | None = None
    seen_in_cinema: bool = False
    model_config = ConfigDict(from_attributes=True)


class FilmWebUserWatchedSyncItem(BaseModel):
    id_media: int
    date: datetime | None = None
    rate: int | None = None


class FilmWebUserWatchedSync(BaseModel):
    """Complete watched history of one user and media type (full Filmweb sync).

    Missing titles are created silently; ``remove_missing`` deletes stored titles
    absent from ``items`` and must only be set when the history is complete.
    """

    filmweb_id: str
    media_type: str = "film"
    items: list[FilmWebUserWatchedSyncItem] = Field(default_factory=list)
    remove_missing: bool = False
    model_config = ConfigDict(from_attributes=True)


class FilmWebUserWatchedSyncResult(BaseModel):
    created: int = 0
    updated: int = 0
    removed: int = 0
    total: int = 0


class FilmwebSessionCookieSet(BaseModel):
    """Raw cookies pasted by the bot admin; only ``_artuser_prm`` is extracted and stored."""

    cookies: str = Field(min_length=1, max_length=20000)


class FilmwebSessionCookie(BaseModel):
    remember_me: str


class FilmwebSessionStatus(BaseModel):
    configured: bool
    valid: bool
    reason: str | None = None
    account_name: str | None = None
    account_id: int | None = None
    jwt_expires_at: str | None = None
    cookie_updated_at: datetime | None = None


class FilmWebUserWatched(BaseModel):
    media: FilmWebMedia
    id_media: int
    filmweb_id: str
    date: datetime | None = None
    rate: int | None = None
    comment: str | None = None
    favorite: bool | None = None
    seen_in_cinema: bool = False
    updated_at: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class FilmWebUserWatchedCinemaUpdate(BaseModel):
    seen_in_cinema: bool


class FilmWebUserWatchlistCreate(BaseModel):
    id_media: int
    filmweb_id: str
    media_type: str = "film"
    title: str | None = None
    year: int | None = None
    poster_url: str | None = None
    priority: int | None = None
    date: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class FilmWebWatchlistSyncItem(BaseModel):
    id_media: int
    priority: int | None = None
    date: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class FilmWebUserWatchlistSync(BaseModel):
    """Full watchlist replacement used to mirror Filmweb deletions."""

    filmweb_id: str
    media_type: str = "film"
    media_ids: list[int] = Field(default_factory=list)
    items: list[FilmWebWatchlistSyncItem] = Field(default_factory=list)
    allow_empty: bool = False
    model_config = ConfigDict(from_attributes=True)


class FilmWebUserWatchlist(BaseModel):
    media: FilmWebMedia
    id_media: int
    filmweb_id: str
    priority: int | None = None
    date: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


#
# FILMWEB EXPORT
#


class FilmWebExportTags(BaseModel):
    """Grouped media tags used by the watched/watchlist export payload."""

    actors: list[str] = Field(default_factory=list)
    directors: list[str] = Field(default_factory=list)
    genres: list[str] = Field(default_factory=list)
    countries: list[str] = Field(default_factory=list)
    awards: list[str] = Field(default_factory=list)
    by_type: dict[str, list[str]] = Field(default_factory=dict)
    entities: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)


class FilmWebWatchedExportItem(FilmWebMediaBase):
    """Single watched title with full media metadata and the user's own fields."""

    type: str = "movie"
    media_type: str | None = None
    end_year: int | None = None
    other_year: int | None = None
    duration: int | None = None
    tags: FilmWebExportTags = Field(default_factory=FilmWebExportTags)
    user_rate: int | None = None
    user_comment: str | None = None
    comment: str | None = None
    favorite: bool | None = None
    seen_in_cinema: bool = False
    date_watched: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class FilmWebWatchlistExportItem(FilmWebMediaBase):
    """Single watchlist title exported for a user."""

    type: str = "movie"
    media_type: str | None = None
    end_year: int | None = None
    duration: int | None = None
    tags: FilmWebExportTags = Field(default_factory=FilmWebExportTags)
    priority: int | None = None
    date: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class FilmWebWatchedExport(BaseModel):
    """Backward-compatible watched export payload with optional full metadata."""

    movies: list[FilmWebWatchedExportItem] = Field(default_factory=list)
    series: list[FilmWebWatchedExportItem] = Field(default_factory=list)
    items: list[FilmWebWatchedExportItem] = Field(default_factory=list)
    watchlist: list[FilmWebWatchlistExportItem] = Field(default_factory=list)
    total_movies: int
    total_series: int
    model_config = ConfigDict(from_attributes=True)


#
# TASKS
#


class TaskTypes(str, Enum):
    SCRAP_FILMWEB_USER = "scrap_filmweb_user"
    SCRAP_FILMWEB_MOVIE = "scrap_filmweb_movie"
    SCRAP_FILMWEB_SERIES = "scrap_filmweb_series"
    SCRAP_FILMWEB_USER_WATCHED_MOVIES = "scrap_filmweb_user_watched_movies"
    SCRAP_FILMWEB_USER_WATCHED_SERIES = "scrap_filmweb_user_watched_series"
    SCRAP_FILMWEB_USER_WATCHLIST_MOVIES = "scrap_filmweb_user_watchlist_movies"
    SCRAP_FILMWEB_USER_WATCHLIST_SERIES = "scrap_filmweb_user_watchlist_series"
    REFRESH_FILMWEB_USER_WATCHED_MOVIES = "refresh_filmweb_user_watched_movies"
    REFRESH_FILMWEB_USER_WATCHED_SERIES = "refresh_filmweb_user_watched_series"
    SYNC_FILMWEB_USER_WATCHED_MOVIES = "sync_filmweb_user_watched_movies"
    SYNC_FILMWEB_USER_WATCHED_SERIES = "sync_filmweb_user_watched_series"
    SEND_DISCORD_NOTIFICATION = "send_discord_notification"


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    ERROR = "error"


class Task(BaseModel):
    task_id: int
    task_status: TaskStatus
    task_type: TaskTypes
    task_job: str
    task_created: datetime
    task_started: Optional[datetime] = None
    task_finished: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class TaskCreate(BaseModel):
    task_status: TaskStatus
    task_type: TaskTypes
    task_job: str
    task_created: Optional[datetime] = None
    task_started: Optional[datetime] = None
    task_finished: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)


class TaskGhostNotificationExample(BaseModel):
    task_id: int
    media_id: int
    media_type: str


class TaskGhostTasks(BaseModel):
    orphan_notifications: int
    orphan_notification_examples: list[TaskGhostNotificationExample]
    unscraped_media_without_task: int
    unknown_or_legacy_tasks: int


class TaskQueueHealth(BaseModel):
    stuck_running_count: int
    stuck_running_longest_seconds: int | None = None
    oldest_queued_priority_age_seconds: int | None = None
    oldest_queued_scrap_age_seconds: int | None = None
    completed_last_15m: int
    completed_last_60m: int
    tasks_per_minute: float
    eta_minutes: float | None = None
    stalled: bool
    recent_errors: list[Task]
    model_config = ConfigDict(from_attributes=True)


class TaskSummary(BaseModel):
    total: int
    by_status: dict[str, int]
    by_type: dict[str, int]
    running: list[Task]
    queued: list[Task]
    oldest: list[Task]
    newest: list[Task]
    ghost_tasks: TaskGhostTasks
    health: TaskQueueHealth
    model_config = ConfigDict(from_attributes=True)


#
# UTILS
#


class DatabaseInfo(BaseModel):
    users_count: int
    filmweb_watched_movies: int
    filmweb_watched_series: int
    discord_guilds: int
