"""Synchronize a user's Filmweb "want to see" list, including deletions.

Task ``scrap_filmweb_user_watchlist_{movies,series}``, queued every 30 minutes
for every mapped user; ``task_job`` is the Filmweb nickname. The whole list is
fetched anonymously in one request (``/user/{nickname}/want2see/{film|serial}``
- note: the nickname, not the numeric user id) and the stored list is replaced
with it, so titles removed on Filmweb disappear locally too.
"""

import datetime
import logging

import ujson

from urllib.parse import quote

from .utils import (
    FilmWeb,
    Task,
    Tasks,
    TaskStatus,
    TaskTypes,
    Updaters,
    extract_watchlist_entries,
)


class Scraper:
    """Mirror one user's watchlist (movies or series) and queue missing metadata."""

    def __init__(
        self,
        headers=None,
        endpoint_url=None,
        session=None,
        server_session=None,
        media_type: str = "film",
    ):
        self.headers = headers
        self.endpoint_url = endpoint_url.rstrip("/") if endpoint_url else endpoint_url
        self.session = session
        self.server_session = server_session
        self.media_type = media_type
        self.fetch = Updaters(headers, self.endpoint_url, session=session).fetch

    @property
    def _kind(self) -> str:
        return "serial" if self.media_type == "serial" else "film"

    def scrap(self, task: Task) -> bool:
        logging.info(f"Syncing user watchlist {self._kind} for user: {task.task_job}")

        raw = self.fetch(
            f"https://www.filmweb.pl/api/v1/user/{quote(task.task_job)}/want2see/{self._kind}"
        )
        if raw is None:
            logging.error(f"Error fetching watchlist for {task.task_job}")
            return False

        try:
            payload = ujson.loads(raw)
            if not isinstance(payload, (list, dict)):
                raise ValueError(f"unexpected watchlist payload type: {type(payload).__name__}")
            entries = extract_watchlist_entries(payload)
        except Exception as exc:
            logging.error(f"Error parsing watchlist for {task.task_job}: {exc}")
            return False

        # An empty list is more likely a Filmweb hiccup than a user deleting
        # everything at once - never wipe the stored watchlist because of it.
        if not entries:
            logging.warning(
                f"Empty or suspicious watchlist payload for {task.task_job}; keeping stored entries"
            )
            tasks = Tasks(self.headers, self.endpoint_url, session=self.server_session)
            return tasks.update_task_status(task.task_id, TaskStatus.COMPLETED)

        # Entries carry the id, the date added and the priority ("level") on Filmweb.
        media_ids = [entry["id_media"] for entry in entries]
        filmweb = FilmWeb(self.headers, self.endpoint_url, session=self.server_session)
        if not filmweb.sync_watchlist(task.task_job, self._kind, media_ids, entries):
            logging.error(f"Error syncing watchlist for {task.task_job}")
            return False

        tasks = Tasks(self.headers, self.endpoint_url, session=self.server_session)
        metadata_task_type = (
            TaskTypes.SCRAP_FILMWEB_SERIES
            if self.media_type == "serial"
            else TaskTypes.SCRAP_FILMWEB_MOVIE
        )
        # Queue metadata (title, poster, ...) for titles not known yet or stale;
        # duplicates of already queued tasks are skipped by the server.
        for media_id in media_ids:
            if filmweb.has_fresh_metadata(media_id):
                continue
            tasks.create_task(
                Task(
                    task_id=0,
                    task_status=TaskStatus.QUEUED,
                    task_type=metadata_task_type,
                    task_job=str(media_id),
                    task_created=datetime.datetime.now(),
                )
            )

        return tasks.update_task_status(task.task_id, TaskStatus.COMPLETED)
