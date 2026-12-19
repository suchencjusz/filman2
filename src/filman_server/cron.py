import datetime
import logging
import os
import time
from threading import Lock, Thread

import requests
import schedule

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
# Every job is pinned to wall-clock times, so a restart (deploy, uvicorn --reload
# in dev) never shifts or postpones it. The queueing endpoints are idempotent:
# they pick stale rows and skip tasks that are already QUEUED/RUNNING.
FULL_SYNC_AT = "04:30"
FULL_SYNC_EVERY_DAYS = 2
# Silent refresh of watched items (comments, favorites, cinema flag): every 6 hours.
# Rates and deletions are also covered by the full sync.
REFRESH_WATCHED_TIMES = tuple(f"{hour:02d}:15" for hour in range(0, 24, 6))
# Metadata TTL refresh of movies/series: four times a day.
METADATA_REFRESH_TIMES = ("00:45", "06:45", "12:45", "18:45")
# A RUNNING task older than this is considered dead and requeued. It must be
# longer than the slowest real task (a full history sync of a big library), or
# a second worker would pick up a task that is still running.
STUCK_TASK_TIMEOUT_MINUTES = 30
STARTUP_RETRY_SECONDS = 30
STARTUP_TASK_PATHS = (
    "/tasks/new/scrap/filmweb/users/movies",
    "/tasks/new/scrap/filmweb/users/series",
    "/tasks/new/scrap/filmweb/users/watchlist/movies",
    "/tasks/new/scrap/filmweb/users/watchlist/series",
    "/tasks/new/sync/filmweb/users/movies",
    "/tasks/new/sync/filmweb/users/series",
)
logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")


class Cron:

    def __init__(self):
        self.schedule = schedule

    @staticmethod
    def execute_task(url, task_name) -> bool:
        """Call a task-queueing endpoint; True when the server answered HTTP 200."""
        try:
            response = requests.get(url, timeout=10)
            logging.info(f"Executed {task_name}: {response.status_code}")
            return response.status_code == 200
        except requests.exceptions.Timeout:
            logging.error(f"Timeout occurred while executing {task_name}")
        except requests.exceptions.RequestException as e:
            logging.error(f"An error occurred while executing {task_name}: {e}")
        return False

    @staticmethod
    def tasks_on_startup():
        """Queue everything a freshly started server should catch up on.

        New votes, watchlists and the full watched history (movies and series),
        regardless of the 48h full sync rhythm - so a restart never leaves a gap.
        Runs from the scheduler until every endpoint answered (the HTTP server may
        not be listening yet), then cancels itself. Duplicates are skipped server-side.
        """
        results = [
            Cron.execute_task(f"http://localhost:8000{path}", f"startup {path}")
            for path in STARTUP_TASK_PATHS
        ]
        if all(results):
            logging.info("Startup tasks queued")
            return schedule.CancelJob
        logging.warning(f"Startup tasks not queued yet; retrying in {STARTUP_RETRY_SECONDS}s")
        return None

    @staticmethod
    def tasks_new_scrap_filmweb_users_series():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/scrap/filmweb/users/series",
            "tasks_new_scrap_filmweb_users_series",
        )

    @staticmethod
    def tasks_new_scrap_filmweb_series():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/scrap/filmweb/series",
            "tasks_new_scrap_filmweb_series",
        )

    @staticmethod
    def tasks_new_scrap_filmweb_users_movies():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/scrap/filmweb/users/movies",
            "tasks_new_scrap_filmweb_users_movies",
        )

    @staticmethod
    def tasks_new_scrap_filmweb_movies():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/scrap/filmweb/movies",
            "tasks_new_scrap_filmweb_movies",
        )

    @staticmethod
    def tasks_refresh_filmweb_users_movies():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/refresh/filmweb/users/movies",
            "tasks_refresh_filmweb_users_movies",
        )

    @staticmethod
    def tasks_refresh_filmweb_users_series():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/refresh/filmweb/users/series",
            "tasks_refresh_filmweb_users_series",
        )

    @staticmethod
    def tasks_sync_filmweb_users_movies():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/sync/filmweb/users/movies",
            "tasks_sync_filmweb_users_movies",
        )

    @staticmethod
    def tasks_sync_filmweb_users_series():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/sync/filmweb/users/series",
            "tasks_sync_filmweb_users_series",
        )

    @staticmethod
    def full_sync_due(today: datetime.date | None = None) -> bool:
        """True every ``FULL_SYNC_EVERY_DAYS`` calendar days.

        Based on the date itself rather than on time since start-up, so frequent
        server restarts (watchtower updates) cannot postpone the sync forever.
        """
        today = today or datetime.date.today()
        return today.toordinal() % FULL_SYNC_EVERY_DAYS == 0

    @staticmethod
    def tasks_sync_filmweb_users_if_due():
        if not Cron.full_sync_due():
            logging.info("Full Filmweb history sync not due today")
            return
        Cron.tasks_sync_filmweb_users_movies()
        Cron.tasks_sync_filmweb_users_series()

    @staticmethod
    def tasks_new_scrap_filmweb_users_watchlist_movies():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/scrap/filmweb/users/watchlist/movies",
            "tasks_new_scrap_filmweb_users_watchlist_movies",
        )

    @staticmethod
    def tasks_new_scrap_filmweb_users_watchlist_series():
        Cron.execute_task(
            "http://localhost:8000/tasks/new/scrap/filmweb/users/watchlist/series",
            "tasks_new_scrap_filmweb_users_watchlist_series",
        )

    @staticmethod
    def tasks_update_stuck_tasks():
        Cron.execute_task(
            f"http://localhost:8000/tasks/update/stuck/{STUCK_TASK_TIMEOUT_MINUTES}",
            "tasks_update_stuck_tasks",
        )

    @staticmethod
    def tasks_update_old_tasks():
        Cron.execute_task("http://localhost:8000/tasks/update/old/20", "tasks_update_old_tasks")

    def schedule_tasks(self):
        # Right after start-up: new votes, watchlists and the full history sync.
        self.schedule.every(STARTUP_RETRY_SECONDS).seconds.do(self.tasks_on_startup)

        # User watched history: exactly every 10 minutes on clock boundaries.
        for minute in range(0, 60, 10):
            hour_at = f":{minute:02d}"
            self.schedule.every().hour.at(hour_at).do(self.tasks_new_scrap_filmweb_users_movies)
            self.schedule.every().hour.at(hour_at).do(self.tasks_new_scrap_filmweb_users_series)

        # User watchlist: every 30 minutes on clock boundaries.
        for minute in (0, 30):
            self.schedule.every().hour.at(f":{minute:02d}").do(
                self.tasks_new_scrap_filmweb_users_watchlist_movies
            )
            self.schedule.every().hour.at(f":{minute:02d}").do(
                self.tasks_new_scrap_filmweb_users_watchlist_series
            )

        # Metadata TTL refresh queues.
        for at in METADATA_REFRESH_TIMES:
            self.schedule.every().day.at(at).do(self.tasks_new_scrap_filmweb_series)
            self.schedule.every().day.at(at).do(self.tasks_new_scrap_filmweb_movies)

        # Silent refresh of already tracked watched items (rates/comments/flags).
        for at in REFRESH_WATCHED_TIMES:
            self.schedule.every().day.at(at).do(self.tasks_refresh_filmweb_users_movies)
            self.schedule.every().day.at(at).do(self.tasks_refresh_filmweb_users_series)

        # Full authenticated history sync (beyond Filmweb's 100 newest votes) every 48h.
        self.schedule.every().day.at(FULL_SYNC_AT).do(self.tasks_sync_filmweb_users_if_due)

        # Tasks management (the only stuck-task recovery; the crawler just
        # requeues its own orphans once at start-up).
        self.schedule.every(5).minutes.do(self.tasks_update_stuck_tasks)
        self.schedule.every(30).minutes.do(self.tasks_update_old_tasks)

        while True:
            try:
                self.schedule.run_pending()
            except Exception as e:
                logging.exception(f"Unexpected error in cron scheduler: {e}")
            time.sleep(3)

    _started = False
    _start_lock = Lock()

    def start(self) -> bool:
        """Start the scheduler thread once per process (jobs live in a global scheduler)."""
        with Cron._start_lock:
            if Cron._started:
                return False
            Cron._started = True
        scheduler_thread = Thread(target=self.schedule_tasks, daemon=True, name="filman-cron")
        scheduler_thread.start()
        return True
