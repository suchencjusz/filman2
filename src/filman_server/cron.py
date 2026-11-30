import logging
import os
import time
from threading import Thread

import requests
import schedule

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")


class Cron:

    def __init__(self):
        self.schedule = schedule

    @staticmethod
    def execute_task(url, task_name):
        try:
            response = requests.get(url, timeout=10)
            logging.info(f"Executed {task_name}: {response.status_code}")
        except requests.exceptions.Timeout:
            logging.error(f"Timeout occurred while executing {task_name}")
        except requests.exceptions.RequestException as e:
            logging.error(f"An error occurred while executing {task_name}: {e}")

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
        Cron.execute_task("http://localhost:8000/tasks/update/stuck/5", "tasks_update_stuck_tasks")

    @staticmethod
    def tasks_update_old_tasks():
        Cron.execute_task("http://localhost:8000/tasks/update/old/20", "tasks_update_old_tasks")

    def schedule_tasks(self):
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
        self.schedule.every(6).hours.do(self.tasks_new_scrap_filmweb_series)
        self.schedule.every(6).hours.do(self.tasks_new_scrap_filmweb_movies)

        # Silent refresh of already tracked watched items (rates/comments/flags).
        self.schedule.every(2).hours.do(self.tasks_refresh_filmweb_users_movies)
        self.schedule.every(2).hours.do(self.tasks_refresh_filmweb_users_series)

        # Tasks management.
        self.schedule.every(5).minutes.do(self.tasks_update_stuck_tasks)
        self.schedule.every(30).minutes.do(self.tasks_update_old_tasks)

        while True:
            try:
                self.schedule.run_pending()
            except Exception as e:
                logging.exception(f"Unexpected error in cron scheduler: {e}")
            time.sleep(3)

    def start(self):
        scheduler_thread = Thread(target=self.schedule_tasks, daemon=True)
        scheduler_thread.start()
