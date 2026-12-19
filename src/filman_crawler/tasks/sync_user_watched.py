"""Full (authenticated) synchronization of a user's watched history.

Anonymous requests only expose the 100 newest votes, so the regular watched
scraper never sees older titles. This task uses the Filmweb session from
``filmweb_auth`` to page through the complete vote list and send it to the
server in one batch:

* ``/users/{id}/votes/{entity}`` (all pages) gives every media id + vote date,
* the same endpoint filtered with ``rateStart=rateEnd=N`` (N = 0..10) gives the
  rate of every title in ~11 extra requests instead of one request per title.

The sync is silent: no Discord notifications. Titles inserted by it are queued
first in the existing silent refresh rotation, which fills in comments,
favorites and the cinema flag from the per-title endpoint.
"""

from __future__ import annotations

import datetime
import logging

from .filmweb_auth import (
    FilmwebAuth,
    FilmwebAuthError,
    fetch_all_votes,
    get_filmweb_auth,
    invalidate_filmweb_auth_cookie,
)
from .utils import Task, Tasks, TaskStatus, Updaters, extract_vote_media_ids, fetch_filmweb_user_id

RATE_VALUES = range(10, -1, -1)  # 10..0; 0 means "seen, not rated"


def _vote_date(vote) -> datetime.datetime | None:
    timestamp = vote.get("timestamp") if isinstance(vote, dict) else None
    if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
        return None
    try:
        # Same conversion as the regular watched scrapers (local naive time).
        return datetime.datetime.fromtimestamp(timestamp / 1000)
    except (OverflowError, OSError, ValueError):
        return None


class Scraper:
    def __init__(
        self,
        headers=None,
        endpoint_url=None,
        session=None,
        server_session=None,
        media_type: str = "film",
        auth: FilmwebAuth | None = None,
    ):
        self.headers = headers
        self.endpoint_url = endpoint_url.rstrip("/") if endpoint_url else endpoint_url
        self.session = session
        self.server_session = server_session
        self.media_type = "serial" if media_type in {"serial", "series"} else "film"
        self._auth = auth
        self._server = Updaters(headers, self.endpoint_url, session=server_session)
        self._tasks = Tasks(headers, self.endpoint_url, session=server_session)

    def scrap(self, task: Task) -> bool:
        filmweb_id = task.task_job
        logging.info(f"Full {self.media_type} history sync for user: {filmweb_id}")

        auth = self._auth or get_filmweb_auth(
            self.headers, endpoint_url=self.endpoint_url, session=self.server_session
        )
        if auth is None:
            logging.error(
                "Full history sync needs a Filmweb session: paste cookies with /admin filmweb_cookies "
                "or set FILMWEB_REMEMBER_ME_COOKIE in the crawler"
            )
            return False

        filmweb_user_id = fetch_filmweb_user_id(filmweb_id, self.headers, session=self.session)
        if filmweb_user_id is None:
            logging.error(f"Error resolving Filmweb user id for {filmweb_id}")
            return False

        try:
            fetched = fetch_all_votes(auth, filmweb_user_id, self.media_type)
            if fetched is None:
                logging.error(
                    f"Could not fetch the complete {self.media_type} history of {filmweb_id} "
                    "(is the Filmweb account a friend of this user?)"
                )
                return False
            votes, total_count = fetched
            rates = self._fetch_rates(auth, filmweb_user_id, total_count)
        except FilmwebAuthError as exc:
            logging.error(f"Filmweb session error during full sync of {filmweb_id}: {exc}")
            if exc.reason == "session_expired":
                invalidate_filmweb_auth_cookie()
            return False

        items = []
        for vote in votes:
            media_ids = extract_vote_media_ids([vote])
            if not media_ids:
                continue
            media_id = int(media_ids[0])
            items.append({"id_media": media_id, "date": _vote_date(vote), "rate": rates.get(media_id)})

        complete = total_count is not None and len(items) == total_count
        if not complete:
            logging.warning(
                f"{self.media_type} history of {filmweb_id} incomplete ({len(items)}/{total_count}); "
                "not removing titles missing on Filmweb"
            )

        if not self._send(filmweb_id, items, remove_missing=complete):
            return False
        return self._tasks.update_task_status(task.task_id, TaskStatus.COMPLETED)

    def _fetch_rates(self, auth: FilmwebAuth, filmweb_user_id: int, total_count: int | None) -> dict[int, int]:
        """Map media id -> rate using the rate filter of the votes endpoint."""
        rates: dict[int, int] = {}
        for rate in RATE_VALUES:
            if total_count is not None and len(rates) >= total_count:
                break
            fetched = fetch_all_votes(
                auth,
                filmweb_user_id,
                self.media_type,
                filters={"rateStart": rate, "rateEnd": rate},
            )
            if fetched is None:
                logging.warning(f"Could not fetch {self.media_type} votes rated {rate}; leaving them unset")
                continue
            for media_id in extract_vote_media_ids(fetched[0]):
                rates.setdefault(int(media_id), rate)
        return rates

    def _send(self, filmweb_id: str, items: list[dict], remove_missing: bool) -> bool:
        payload = {
            "filmweb_id": filmweb_id,
            "media_type": self.media_type,
            "items": [
                {**item, "date": item["date"].isoformat() if item["date"] else None} for item in items
            ],
            "remove_missing": remove_missing,
        }
        response = self._server._request("POST", f"{self.endpoint_url}/filmweb/watched/sync", json=payload)
        if response is None or response.status_code != 200:
            status = getattr(response, "status_code", "request error")
            logging.error(f"Error sending full {self.media_type} sync for {filmweb_id}: {status}")
            return False

        try:
            result = response.json()
        except ValueError:
            result = {}
        logging.info(
            f"Full {self.media_type} sync for {filmweb_id}: total {len(items)}, "
            f"created {result.get('created')}, updated {result.get('updated')}, removed {result.get('removed')}"
        )
        return True
