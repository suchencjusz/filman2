"""Metadata scraper for a single Filmweb series (task ``scrap_filmweb_series``).

``task_job`` is the Filmweb series id. The task fetches title, year, poster,
synopsis, community/critics ratings, vote distribution and tags (directors,
cast, genres, countries) via ``utils.fetch_media_details`` and stores them with
``POST /filmweb/media``.

Metadata past its TTL (``filman_server.database.metadata_ttl``) is refreshed; fresher
metadata is skipped without any Filmweb request. Tasks are queued by the
watched/watchlist scrapers, the full history sync and the 6-hourly server job.
"""

import logging

from .utils import FilmWeb, FilmWebMediaCreate, Task, Tasks, TaskStatus, Updaters, fetch_media_details


class Scraper:
    """Fetch and store the metadata of one series."""

    def __init__(self, headers=None, series_id=None, endpoint_url=None, session=None, server_session=None):
        self.headers = headers
        self.series_id = series_id
        self.endpoint_url = endpoint_url
        self.session = session
        self.server_session = server_session
        # ``fetch_media_details`` takes any object with a ``fetch(url)`` method;
        # this one is rate limited and retries HTTP 429 (see ``utils.Updaters``).
        self.fetch = Updaters(headers, endpoint_url, session=session).fetch

    def scrap(self, task: Task):
        logging.debug(f"Scraping series data for series: {task.task_job}")

        try:
            series_id = int(task.task_job)
        except (TypeError, ValueError):
            logging.error(f"Invalid series id: {task.task_job}")
            return False

        # Several tasks may queue the same title; skip the Filmweb requests when the
        # stored metadata is still within its TTL.
        filmweb = FilmWeb(self.headers, self.endpoint_url, session=self.server_session)
        if filmweb.has_fresh_metadata(series_id):
            tasks = Tasks(self.headers, self.endpoint_url, session=self.server_session)
            logging.info(f"Series {series_id} metadata is fresh; skipping Filmweb request")
            return tasks.update_task_status(task.task_id, TaskStatus.COMPLETED)

        # 4+ Filmweb requests: info, rating, preview, critics rating (+ description fallback,
        # counters and, if needed, seasons/episodes to compute the total duration)
        media = fetch_media_details(
            self, series_id, "serial", known_release_date=filmweb.stored_release_date(series_id)
        )
        if media is None:
            logging.error(f"Error fetching series data for series: {task.task_job}")
            return False

        logging.debug(f"Updating series data for series: {task.task_job}")

        update = self.update_data(media=media, task_id=task.task_id)

        if update:
            logging.info(f"Updated series {media.title} ({media.year})")
        else:
            logging.error(f"Error updating series {media.title} ({media.year})")

        logging.debug(f"Scraping series data for series: {task.task_job} finished")

        return update

    def update_data(self, media: FilmWebMediaCreate, task_id: int):
        """Upsert the metadata on the server, then mark the task completed.

        Returns False on any failure; the worker then marks the task as error.
        """
        try:
            logging.debug(f"Updating series data for series: {media.id}")

            filmweb = FilmWeb(self.headers, self.endpoint_url, session=self.server_session)
            updated = filmweb.update_media(media)
            if not updated:
                return False
            logging.debug(f"Series data updated for series: {media.id} updated")

            tasks = Tasks(self.headers, self.endpoint_url, session=self.server_session)
            if not tasks.update_task_status(task_id, TaskStatus.COMPLETED):
                return False
            logging.debug(f"Task status updated for task: {task_id}")

            return True
        except Exception as e:
            logging.error(f"Error updating series data for series: {media.id}")
            logging.error(e)
            return False
