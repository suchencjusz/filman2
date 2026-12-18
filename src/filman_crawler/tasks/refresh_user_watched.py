"""Silent refresh of already tracked watched movies/series.

The regular watched scraper only processes titles it has never seen before, so
edits made later on Filmweb (comment, rate, favorite, cinema flag) never reach
the database. This module walks a rotating batch of already tracked entries and
re-fetches the per-title vote payload.

Refreshing must be completely silent: no ``send_discord_notification`` tasks and
no metadata scraping tasks are created here.

Titles inserted by the full history sync have never been refreshed
(``updated_at`` is NULL). While such a backlog exists, a task processes up to
``BACKLOG_BATCH_SIZE`` of them and queues its own continuation, so a fresh
history of hundreds of titles is completed within minutes instead of waiting
for the 2-hourly rotation. A batch stays small enough to finish well before the
server's 5-minute stuck-task recovery.
"""

from __future__ import annotations

import datetime
import logging
from urllib.parse import quote

from filman_server.database.schemas import FilmWebUserWatchedCreate

from .utils import FilmWeb, Task, Tasks, TaskStatus, TaskTypes, Updaters, fetch_filmweb_user_id

REFRESH_BATCH_SIZE = 20
BACKLOG_BATCH_SIZE = 50
FILMWEB_VOTE_URL = "https://www.filmweb.pl/api/v1/users/{user_id}/votes/{kind}/{media_id}"


def _parse_watched_date(value) -> datetime.datetime | None:
    """Parse a Filmweb vote timestamp (ms epoch) or an ISO datetime string."""
    if value is None:
        return None

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.datetime.fromtimestamp(value / 1000)
        except (OverflowError, OSError, ValueError):
            return None

    if isinstance(value, datetime.datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None

    if parsed.tzinfo is not None:
        return parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return parsed


class Scraper:
    """Refresh existing watched entries without notifying Discord."""

    def __init__(
        self,
        headers=None,
        endpoint_url=None,
        session=None,
        server_session=None,
        media_type: str = "film",
        batch_size: int = REFRESH_BATCH_SIZE,
    ):
        self.headers = headers
        self.endpoint_url = endpoint_url.rstrip("/") if endpoint_url else endpoint_url
        self.session = session
        self.server_session = server_session
        self.media_type = media_type
        self.batch_size = batch_size

        self._filmweb = Updaters(headers, endpoint_url=None, session=session)
        self._server = Updaters(headers, self.endpoint_url, session=server_session)
        self._filmweb_writer = FilmWeb(headers, self.endpoint_url, session=server_session)
        self._tasks = Tasks(headers, self.endpoint_url, session=server_session)

    @property
    def _vote_kind(self) -> str:
        """Filmweb API path segment for the current media type."""
        return "serial" if self.media_type == "serial" else "film"

    def scrap(self, task: Task) -> bool:
        logging.info(f"Refreshing watched {self._vote_kind} entries for user: {task.task_job}")

        backlog = self._stale_media_ids(task.task_job, limit=BACKLOG_BATCH_SIZE, never_refreshed=True)
        if backlog is None:
            return False

        if len(backlog) >= BACKLOG_BATCH_SIZE:
            media_ids = backlog
        else:
            # Small (or no) backlog: also run the regular rotation. Never refreshed rows
            # sort first, so titles that keep failing cannot starve the rotation.
            regular = self._stale_media_ids(task.task_job, limit=len(backlog) + self.batch_size)
            if regular is None:
                return False
            media_ids = list(dict.fromkeys(backlog + regular))
        backlog_ids = set(backlog)

        if not media_ids:
            logging.info(f"No watched {self._vote_kind} entries to refresh for {task.task_job}")
            return self._tasks.update_task_status(task.task_id, TaskStatus.COMPLETED)

        filmweb_user_id = fetch_filmweb_user_id(task.task_job, self.headers, session=self.session)
        if filmweb_user_id is None:
            logging.error(f"Error resolving Filmweb user id for {task.task_job}")
            return False

        refreshed = 0
        refreshed_backlog = 0
        for media_id in media_ids:
            payload = self._fetch_vote(filmweb_user_id, media_id)
            if payload is None:
                continue

            watched = self._build_watched(task.task_job, media_id, payload)

            if not self._filmweb_writer.add_watched(watched):
                logging.warning(f"Could not refresh watched entry {media_id} for {task.task_job}")
                continue

            refreshed += 1
            if media_id in backlog_ids:
                refreshed_backlog += 1

        logging.info(
            f"Refreshed {refreshed}/{len(media_ids)} watched {self._vote_kind} entries for {task.task_job}"
        )
        if not self._tasks.update_task_status(task.task_id, TaskStatus.COMPLETED):
            return False

        # More never-refreshed titles are probably waiting; continue only while making
        # progress so titles that keep failing cannot loop forever.
        if len(backlog) >= BACKLOG_BATCH_SIZE and refreshed_backlog > 0:
            self._queue_continuation(task)
        return True

    def _queue_continuation(self, task: Task) -> None:
        created = self._tasks.create_task(
            Task(
                task_id=0,
                task_status=TaskStatus.QUEUED,
                task_type=(
                    TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES
                    if self.media_type == "serial"
                    else TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES
                ),
                task_job=task.task_job,
                task_created=datetime.datetime.now(),
            )
        )
        if created:
            logging.info(f"Queued next watched {self._vote_kind} backlog batch for {task.task_job}")
        else:
            logging.warning(f"Could not queue next watched {self._vote_kind} backlog batch for {task.task_job}")

    def _stale_media_ids(self, filmweb_id: str, limit: int, never_refreshed: bool = False) -> list[int] | None:
        params = {"filmweb_id": filmweb_id, "media_type": self.media_type, "limit": limit}
        if never_refreshed:
            params["never_refreshed"] = "true"
        response = self._server._request(
            "GET",
            f"{self.endpoint_url}/filmweb/user/watched/stale",
            params=params,
        )
        if response is None:
            logging.error(f"Error fetching stale watched ids for {filmweb_id}")
            return None
        if response.status_code != 200:
            logging.error(f"Error fetching stale watched ids for {filmweb_id}: HTTP {response.status_code}")
            return None

        try:
            return [int(media_id) for media_id in response.json()]
        except (TypeError, ValueError) as exc:
            logging.error(f"Invalid stale watched payload for {filmweb_id}: {exc}")
            return None

    def _fetch_vote(self, filmweb_user_id: int, media_id: int) -> dict | None:
        url = FILMWEB_VOTE_URL.format(user_id=filmweb_user_id, kind=self._vote_kind, media_id=media_id)
        response = self._filmweb._request("GET", url)
        if response is None:
            logging.warning(f"Error fetching watched vote for {self._vote_kind} {media_id}")
            return None

        if response.status_code == 404:
            logging.warning(f"Watched {self._vote_kind} {media_id} no longer exists on Filmweb; skipping")
            return None

        if response.status_code != 200:
            logging.warning(
                f"Unexpected status fetching watched vote for {self._vote_kind} {media_id}: "
                f"HTTP {response.status_code}"
            )
            return None

        try:
            payload = response.json()
        except ValueError as exc:
            logging.warning(f"Invalid JSON for watched {self._vote_kind} {media_id}: {exc}")
            return None

        if not isinstance(payload, dict):
            logging.warning(f"Invalid watched vote payload for {self._vote_kind} {media_id}")
            return None

        return payload

    def _build_watched(
        self,
        filmweb_id: str,
        media_id: int,
        payload: dict,
    ) -> FilmWebUserWatchedCreate:
        watch_date = _parse_watched_date(payload.get("timestamp"))
        if watch_date is None:
            # Filmweb does not always return the vote date; keep the stored one.
            watch_date = self._existing_watch_date(filmweb_id, media_id)

        return FilmWebUserWatchedCreate(
            id_media=media_id,
            filmweb_id=filmweb_id,
            media_type=self.media_type,
            date=watch_date,
            rate=payload.get("rate", 0),
            comment=payload.get("comment"),
            favorite=bool(payload.get("favorite", False)),
            seen_in_cinema=bool(payload.get("seenInCinema", False)),
        )

    def _existing_watch_date(self, filmweb_id: str, media_id: int) -> datetime.datetime | None:
        response = self._server._request(
            "GET",
            f"{self.endpoint_url}/filmweb/watched/{quote(str(filmweb_id), safe='')}/{media_id}",
        )
        if response is None:
            return None
        if response.status_code != 200:
            logging.warning(f"Could not read stored watch date for {self._vote_kind} {media_id}")
            return None

        try:
            return _parse_watched_date(response.json().get("date"))
        except (AttributeError, ValueError) as exc:
            logging.warning(f"Invalid stored watch date for {self._vote_kind} {media_id}: {exc}")
            return None
