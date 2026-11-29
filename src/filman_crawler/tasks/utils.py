import datetime
import logging
import threading
import time
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import requests
import ujson

from filman_server.database.schemas import (
    FilmWebMediaCreate,
    FilmWebTagBase,
    FilmWebUserWatchedCreate,
    FilmWebUserWatchlistCreate,
    Task,
    TaskStatus,
    TaskTypes,
)

DEFAULT_TIMEOUT = (5, 15)
SERVER_HEADERS = {"Accept": "application/json"}
FILMWEB_REQUEST_INTERVAL_SECONDS = 1.1
FILMWEB_429_MIN_COOLDOWN_SECONDS = 10.0
FILMWEB_USER_ID_CACHE_TTL_SECONDS = 3600.0
METADATA_TTL = datetime.timedelta(days=7)


class FilmWebRateLimiter:
    """Process-wide request pacing and cooldown shared by all crawler threads."""

    def __init__(self, min_interval=FILMWEB_REQUEST_INTERVAL_SECONDS, sleep=None, monotonic=None):
        self.min_interval = min_interval
        self._sleep = sleep or time.sleep
        self._monotonic = monotonic or time.monotonic
        self._lock = threading.Lock()
        self._next_request_at = 0.0
        self._cooldown_until = 0.0
        self._cooldown_version = 0

    def wait(self) -> None:
        while True:
            with self._lock:
                now = self._monotonic()
                request_at = max(now, self._next_request_at, self._cooldown_until)
                self._next_request_at = request_at + self.min_interval
                cooldown_version = self._cooldown_version
                delay = max(0.0, request_at - now)

            if delay:
                self._sleep(delay)

            with self._lock:
                if cooldown_version == self._cooldown_version:
                    return

    def impose_cooldown(self, seconds: float) -> None:
        seconds = max(FILMWEB_429_MIN_COOLDOWN_SECONDS, seconds)
        with self._lock:
            self._cooldown_until = max(self._cooldown_until, self._monotonic() + seconds)
            self._next_request_at = max(self._next_request_at, self._cooldown_until)
            self._cooldown_version += 1


_filmweb_rate_limiter = FilmWebRateLimiter()
_filmweb_user_id_cache: dict[str, tuple[float, int]] = {}
_filmweb_user_id_cache_lock = threading.Lock()


def _retry_after_seconds(response: requests.Response) -> float:
    value = (getattr(response, "headers", None) or {}).get("Retry-After")
    if value is None:
        return FILMWEB_429_MIN_COOLDOWN_SECONDS

    try:
        seconds = float(value)
    except (TypeError, ValueError):
        try:
            retry_at = parsedate_to_datetime(str(value))
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=datetime.timezone.utc)
            seconds = (retry_at - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return FILMWEB_429_MIN_COOLDOWN_SECONDS

    return max(FILMWEB_429_MIN_COOLDOWN_SECONDS, seconds)


def is_metadata_fresh(metadata_updated_at, now: datetime.datetime | None = None) -> bool:
    if not metadata_updated_at:
        return False
    if isinstance(metadata_updated_at, str):
        try:
            metadata_updated_at = datetime.datetime.fromisoformat(metadata_updated_at.replace("Z", "+00:00"))
        except ValueError:
            return False
    if not isinstance(metadata_updated_at, datetime.datetime):
        return False

    now = now or datetime.datetime.now(datetime.timezone.utc)
    if metadata_updated_at.tzinfo is not None:
        metadata_updated_at = metadata_updated_at.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    if now.tzinfo is not None:
        now = now.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return metadata_updated_at >= now - METADATA_TTL


class Updaters:
    def __init__(self, headers, endpoint_url, session: requests.Session | None = None):
        self.headers = headers
        self.endpoint_url = endpoint_url.rstrip("/") if endpoint_url else endpoint_url
        self.session = session

    def _request(self, method: str, url: str, timeout=DEFAULT_TIMEOUT, **kwargs) -> requests.Response | None:
        is_server_url = bool(self.endpoint_url and url.startswith(self.endpoint_url))
        if "headers" not in kwargs:
            kwargs["headers"] = SERVER_HEADERS if is_server_url else self.headers

        http = self.session or requests
        if not is_server_url:
            _filmweb_rate_limiter.wait()

        try:
            response = http.request(method.upper(), url, timeout=timeout, **kwargs)
        except requests.RequestException as e:
            logging.error(f"Request error ({method.upper()} {url}): {e}")
            return None

        if not is_server_url and response.status_code == 429:
            cooldown = _retry_after_seconds(response)
            logging.warning(f"Rate limited ({method.upper()} {url}); global cooldown: {cooldown:.0f} seconds")
            _filmweb_rate_limiter.impose_cooldown(cooldown)
            _filmweb_rate_limiter.wait()
            try:
                response = http.request(method.upper(), url, timeout=timeout, **kwargs)
            except requests.RequestException as e:
                logging.error(f"Request error on retry ({method.upper()} {url}): {e}")
                return None
            if response.status_code == 429:
                _filmweb_rate_limiter.impose_cooldown(_retry_after_seconds(response))

        return response

    def fetch(self, url, method="GET", **kwargs) -> str | None:
        """
        Fetch data from a URL using the specified HTTP method.

        :param url: The URL to fetch data from.
        :param method: The HTTP method to use ('GET', 'POST', 'DELETE', 'PUT').
        :param kwargs: Additional arguments to pass to the requests method.
        :return: The response text or None if an error occurred.
        """
        method = method.upper()
        if method not in {"GET", "POST", "DELETE", "PUT"}:
            logging.error(f"Unsupported HTTP method: {method}")
            return None

        response = self._request(method, url, **kwargs)
        if response is None:
            return None

        if response.status_code != 200:
            logging.error(f"Error fetching {url}: HTTP {response.status_code}")
            return None

        return response.text

    def _call_server(self, method: str, path: str, error_context: str, **kwargs) -> bool:
        response = self._request(method, f"{self.endpoint_url}{path}", **kwargs)
        if response is None:
            logging.error(f"{error_context}: request failed")
            return False

        if response.status_code != 200:
            logging.error(f"{error_context}: HTTP {response.status_code} - {response.text}")
            return False

        return True


class Tasks(Updaters):
    def update_task_status(self, task_id: int, task_status: TaskStatus) -> bool:
        return self._call_server(
            "GET",
            f"/tasks/update/status/{task_id}/{task_status.value}",
            "Error updating task status",
        )

    def create_task(self, task: Task) -> bool:
        return self._call_server(
            "POST",
            "/tasks/create",
            "Error creating task",
            json={
                "task_id": task.task_id,
                "task_status": task.task_status.value,
                "task_type": task.task_type.value,
                "task_job": task.task_job,
                "task_created": task.task_created.isoformat(),
            },
        )


class DiscordNotifications(Updaters):
    def send_notification(self, filmweb_id: str, media_type: str, media_id: int) -> bool:
        tasks = Tasks(self.headers, self.endpoint_url, session=self.session)
        created = tasks.create_task(
            Task(
                task_id=0,
                task_status=TaskStatus.QUEUED,
                task_type=TaskTypes.SEND_DISCORD_NOTIFICATION,
                task_job=f"{filmweb_id},{media_type},{media_id}",
                task_created=datetime.datetime.now(),
            )
        )

        if not created:
            logging.error("Error creating task: SEND_DISCORD_NOTIFICATION")
            return False

        return True


class FilmWeb(Updaters):
    def has_fresh_metadata(self, media_id: int) -> bool:
        response = self._request("GET", f"{self.endpoint_url}/filmweb/media/{media_id}")
        if response is None or response.status_code == 404:
            return False
        if response.status_code != 200:
            logging.warning(f"Error checking metadata freshness for {media_id}: HTTP {response.status_code}")
            return False
        try:
            return is_metadata_fresh(response.json().get("metadata_updated_at"))
        except (AttributeError, ValueError, TypeError) as exc:
            logging.warning(f"Invalid metadata response for {media_id}: {exc}")
            return False

    def update_media(self, media: FilmWebMediaCreate) -> bool:
        return self._call_server(
            "POST",
            "/filmweb/media",
            "Error updating media data",
            json=media.model_dump(mode="json"),
        )

    def add_watched(self, info: FilmWebUserWatchedCreate) -> bool:
        return self._call_server(
            "POST",
            "/filmweb/watched",
            "Error adding watched media",
            json=info.model_dump(mode="json"),
        )

    def add_watchlist(self, item: FilmWebUserWatchlistCreate) -> bool:
        return self._call_server(
            "POST",
            "/filmweb/watchlist",
            "Error adding watchlist media",
            json=item.model_dump(mode="json"),
        )

    def sync_watchlist(
        self,
        filmweb_id: str,
        media_type: str,
        media_ids: list[int],
    ) -> bool:
        """Synchronize a user's watchlist by upserting each media item."""
        success = True
        for media_id in media_ids:
            item = FilmWebUserWatchlistCreate(
                id_media=media_id,
                filmweb_id=filmweb_id,
                media_type=media_type,
            )
            if not self.add_watchlist(item):
                success = False
        return success


def fetch_filmweb_user_id(
    filmweb_id: str,
    headers: dict | None,
    session: requests.Session | None = None,
) -> int | None:
    """Resolve a Filmweb username, using a process-wide one-hour cache."""
    now = time.monotonic()
    with _filmweb_user_id_cache_lock:
        cached = _filmweb_user_id_cache.get(filmweb_id)
        if cached is not None and now - cached[0] < FILMWEB_USER_ID_CACHE_TTL_SECONDS:
            return cached[1]
        if cached is not None:
            _filmweb_user_id_cache.pop(filmweb_id, None)

    url = f"https://www.filmweb.pl/api/v1/users/{quote(filmweb_id)}/id"
    response = Updaters(headers, endpoint_url=None, session=session)._request("GET", url)
    if response is None:
        return None
    if response.status_code != 200:
        logging.error(f"Filmweb user id lookup failed for {filmweb_id}: HTTP {response.status_code}")
        return None

    try:
        user_id = response.json().get("userId")
        user_id = int(user_id) if user_id is not None else None
    except Exception as exc:
        logging.error(f"Error parsing Filmweb user id response for {filmweb_id}: {exc}")
        return None

    if user_id is not None:
        with _filmweb_user_id_cache_lock:
            _filmweb_user_id_cache[filmweb_id] = (time.monotonic(), user_id)
    return user_id


def extract_vote_media_ids(votes: list) -> list[int]:
    """Extract numeric media IDs from Filmweb votes API items."""
    media_ids: list[int] = []
    for vote in votes:
        if isinstance(vote, dict) and "id" in vote:
            vote_id = vote.get("id")
            media_id = vote_id.get("id") if isinstance(vote_id, dict) else vote_id
        elif isinstance(vote, (list, tuple)) and len(vote) > 0:
            media_id = vote[0]
        else:
            media_id = None

        if media_id is not None:
            media_ids.append(media_id)
    return media_ids


def extract_watchlist_media_ids(items: list | dict | None) -> list[int]:
    """Extract numeric media IDs from a Filmweb want2see response."""
    if isinstance(items, dict):
        items = items.get("want2see") or items.get("items") or items.get("watchlist") or []

    media_ids: list[int] = []
    for item in items or []:
        if isinstance(item, int):
            media_id = item
        elif isinstance(item, dict):
            media_id = (
                item.get("id")
                or item.get("mediaId")
                or item.get("entityId")
                or item.get("filmId")
            )
            if isinstance(media_id, dict):
                media_id = media_id.get("id")
        elif isinstance(item, (list, tuple)) and item:
            media_id = item[0]
        else:
            media_id = None

        if media_id is not None:
            try:
                media_ids.append(int(media_id))
            except (TypeError, ValueError):
                continue
    return media_ids


def _fetch_json(fetcher, url: str):
    raw = fetcher.fetch(url) if hasattr(fetcher, "fetch") else fetcher(url)
    if raw is None:
        return None
    try:
        return ujson.loads(raw)
    except Exception as exc:
        logging.warning(f"Error parsing JSON from {url}: {exc}")
        return None


def _tag_name(tag) -> str | None:
    if isinstance(tag, str):
        return tag
    if not isinstance(tag, dict):
        return None
    name = tag.get("name")
    if isinstance(name, dict):
        name = name.get("text")
    return str(name) if name else None


def _tag_external_id(tag) -> int | None:
    if not isinstance(tag, dict):
        return None
    external_id = tag.get("id") or tag.get("externalId")
    try:
        return int(external_id) if external_id is not None else None
    except (TypeError, ValueError):
        return None


def _build_tag(tag_type: str, tag) -> FilmWebTagBase | None:
    name = _tag_name(tag)
    if not name:
        return None
    return FilmWebTagBase(
        type=tag_type,
        external_id=_tag_external_id(tag),
        name=name,
    )


def _as_int(value) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _as_float(value) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def fetch_media_details(
    fetcher,
    media_id: int,
    media_type: str,
) -> FilmWebMediaCreate | None:
    """Fetch complete Filmweb metadata for a movie or series."""
    info_url = f"https://www.filmweb.pl/api/v1/title/{media_id}/info"
    rating_url = f"https://www.filmweb.pl/api/v1/film/{media_id}/rating"

    info = _fetch_json(fetcher, info_url)
    rating = _fetch_json(fetcher, rating_url)
    if not isinstance(info, dict) or not isinstance(rating, dict):
        logging.error(f"Missing required metadata for media {media_id}")
        return None

    preview = _fetch_json(fetcher, f"https://www.filmweb.pl/api/v1/film/{media_id}/preview")
    if not isinstance(preview, dict):
        preview = {}

    synopsis = preview.get("plotOrDescriptionSynopsis")
    if not synopsis and isinstance(preview.get("plot"), dict):
        synopsis = preview["plot"].get("synopsis")
    if not synopsis:
        description = _fetch_json(fetcher, f"https://www.filmweb.pl/api/v1/film/{media_id}/description")
        if isinstance(description, dict):
            synopsis = description.get("description")

    international_title = preview.get("internationalTitle")
    if isinstance(international_title, dict):
        international_title = international_title.get("title")

    cover_photo = preview.get("coverPhoto") or {}
    cover_url = None
    if isinstance(cover_photo, dict):
        cover_url = (
            (cover_photo.get("photo") or {}).get("sourcePath")
            if isinstance(cover_photo.get("photo"), dict)
            else None
        ) or cover_photo.get("mobilePath")

    tags: list[FilmWebTagBase] = []
    for tag in preview.get("directors") or []:
        built = _build_tag("director", tag)
        if built:
            tags.append(built)
    for tag in preview.get("mainCast") or []:
        built = _build_tag("actor", tag)
        if built:
            tags.append(built)
    for tag in preview.get("genres") or []:
        built = _build_tag("genre", tag)
        if built:
            tags.append(built)
    for tag in preview.get("countries") or []:
        if isinstance(tag, dict):
            name = tag.get("code") or tag.get("name")
            if isinstance(name, dict):
                name = name.get("text")
            built = _build_tag("country", {"id": tag.get("id"), "name": name})
        else:
            built = _build_tag("country", tag)
        if built:
            tags.append(built)

    votes_distribution = {
        str(i): rating[f"countVote{i}"]
        for i in range(1, 11)
        if f"countVote{i}" in rating
    }

    title = info.get("title")
    title = str(title)[:255] if title is not None else None
    poster_url = info.get("posterPath")
    poster_url = str(poster_url)[:255] if poster_url is not None else None
    cover_url = str(cover_url)[:255] if cover_url is not None else None

    duration = _as_int(preview.get("duration"))
    episodes_count = None
    seasons_count = None

    if media_type == "serial":
        counters = _fetch_json(fetcher, f"https://www.filmweb.pl/api/v1/film/{media_id}/counters")
        if isinstance(counters, dict):
            seasons_count = _as_int(counters.get("seasons_count"))
            episodes_count = _as_int(counters.get("episodes_count"))

        if duration and episodes_count:
            duration *= episodes_count
        else:
            seasons = _fetch_json(fetcher, f"https://www.filmweb.pl/api/v1/serial/{media_id}/seasons")
            if isinstance(seasons, dict):
                seasons = seasons.get("seasons") or []
            if isinstance(seasons, list) and len(seasons) <= 30:
                total_minutes = 0
                for index, season in enumerate(seasons, start=1):
                    if isinstance(season, dict):
                        season_number = (
                            season.get("season")
                            or season.get("number")
                            or season.get("seasonNumber")
                            or season.get("id")
                            or index
                        )
                    else:
                        season_number = season or index
                    episodes = _fetch_json(
                        fetcher,
                        f"https://www.filmweb.pl/api/v1/serial/{media_id}/season/{season_number}/episodes",
                    )
                    if isinstance(episodes, dict):
                        episodes = episodes.get("episodes") or []
                    if isinstance(episodes, list):
                        for episode in episodes:
                            if isinstance(episode, dict):
                                total_minutes += _as_int(
                                    episode.get("duration") or episode.get("minutes") or 0
                                ) or 0
                if total_minutes > 0:
                    duration = total_minutes
                elif episodes_count and duration:
                    duration = episodes_count * duration

    return FilmWebMediaCreate(
        id=media_id,
        media_type=media_type,
        sub_type=info.get("subType"),
        title=title,
        original_title=info.get("originalTitle"),
        international_title=international_title,
        year=_as_int(info.get("year")),
        end_year=_as_int(info.get("otherYear")),
        duration=duration,
        episodes_count=episodes_count,
        seasons_count=seasons_count,
        poster_url=poster_url,
        cover_url=cover_url,
        synopsis=synopsis,
        site_recommends=bool(preview.get("siteRecommends", False)),
        community_rate=_as_float(rating.get("rate")),
        community_votes=_as_int(rating.get("count")),
        want_to_see_count=_as_int(rating.get("countWantToSee")),
        votes_distribution=votes_distribution,
        critics_rate=None,
        critics_votes=None,
        tags=tags,
        metadata_updated_at=datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None),
    )
