import datetime
import logging
import os
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait

import requests
import sentry_sdk
from fake_useragent import UserAgent
from sentry_sdk.integrations.logging import LoggingIntegration

from filman_crawler.tasks.refresh_user_watched import Scraper as user_watched_refresh_scrapper
from filman_crawler.tasks.scrap_movie import Scraper as movie_scrapper
from filman_crawler.tasks.scrap_series import Scraper as series_scrapper
from filman_crawler.tasks.scrap_user_watchlist import Scraper as user_watchlist_scrapper
from filman_crawler.tasks.scrap_user_watched_movies import Scraper as user_watched_movies_scrapper
from filman_crawler.tasks.scrap_user_watched_series import Scraper as user_watched_series_scrapper
from filman_crawler.tasks.utils import DEFAULT_TIMEOUT, SERVER_HEADERS, Tasks
from filman_server.database.schemas import Task, TaskStatus, TaskTypes

LOG_LEVEL = os.environ.get("LOG_LEVEL", "DEBUG")
logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

CORE_ENDPOINT = os.environ.get("CORE_ENDPOINT", "http://localhost:8001").rstrip("/")
FALLBACK_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)


def _build_user_agent() -> str:
    try:
        return UserAgent().random
    except Exception as exc:
        logging.warning(f"Failed to initialize fake_useragent, using fallback: {exc}")
        return FALLBACK_USER_AGENT


HEADERS = {
    "User-Agent": _build_user_agent(),
    "x-locale": "pl_PL",
    "Host": "www.filmweb.pl",
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.5",
    "Accept-Encoding": "gzip, deflate",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "If-Modified-Since": "0",
    "Origin": "https://www.filmweb.pl",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-origin",
    "Sec-GPC": "1",
    "TE": "trailers",
}

if os.environ.get("FILMWEB_COOKIE"):
    HEADERS["Cookie"] = os.environ["FILMWEB_COOKIE"]

ALLOWED_TASKS = [
    TaskTypes.SCRAP_FILMWEB_MOVIE,
    TaskTypes.SCRAP_FILMWEB_SERIES,
    TaskTypes.SCRAP_FILMWEB_USER_WATCHED_MOVIES,
    TaskTypes.SCRAP_FILMWEB_USER_WATCHED_SERIES,
    TaskTypes.SCRAP_FILMWEB_USER_WATCHLIST_MOVIES,
    TaskTypes.SCRAP_FILMWEB_USER_WATCHLIST_SERIES,
    TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES,
    TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES,
]

TASK_TYPES = [task for task in ALLOWED_TASKS]

sentry_logging = LoggingIntegration(
    level=logging.WARNING,
    event_level=logging.ERROR,  # Capture info and above as breadcrumbs  # Send errors as events
)


if os.environ.get("SENTRY_ENABLED", "false") == "true":
    sentry_sdk.init(dsn=os.environ.get("SENTRY_DSN"), integrations=[sentry_logging])

BASE_WAIT_SECONDS = 2
MAX_BACKOFF_SECONDS = 30
OUTAGE_ERROR_LOG_INTERVAL_SECONDS = 60
TASK_POLL_INTERVAL_SECONDS = 5
PERIODIC_SCHEDULER_INTERVAL_MINUTES = 10
STUCK_TASK_RECOVERY_INTERVAL_SECONDS = 600
STUCK_TASK_TIMEOUT_MINUTES = 15
MAX_WORKERS = 3
PERIODIC_TASK_PATHS = (
    "/tasks/new/scrap/filmweb/users/movies",
    "/tasks/new/scrap/filmweb/users/series",
)

_server_session = requests.Session()
_worker_sessions = threading.local()
_last_outage_error_log = 0.0


def _get_worker_sessions() -> tuple[requests.Session, requests.Session]:
    if not hasattr(_worker_sessions, "server"):
        _worker_sessions.server = requests.Session()
        _worker_sessions.filmweb = requests.Session()
    return _worker_sessions.server, _worker_sessions.filmweb


def _log_server_connection_error(message: str) -> None:
    """Rate-limit error logs during prolonged server outages to avoid Sentry event floods."""
    global _last_outage_error_log
    now = time.monotonic()
    if now - _last_outage_error_log >= OUTAGE_ERROR_LOG_INTERVAL_SECONDS:
        _last_outage_error_log = now
        logging.error(message)
    else:
        logging.warning(message)


def check_there_are_any_tasks() -> bool:
    try:
        r = _server_session.head(
            f"{CORE_ENDPOINT}/tasks/get/to_do",
            params={"task_types": TASK_TYPES},
            headers=SERVER_HEADERS,
            timeout=DEFAULT_TIMEOUT,
        )
        return r.status_code == 200
    except requests.RequestException as e:
        _log_server_connection_error(f"Error checking tasks: {e}")
        return False


def get_task_to_do() -> tuple[Task | None, bool]:
    """Fetch next queued task. Returns (task, server_reachable)."""
    try:
        r = _server_session.get(
            f"{CORE_ENDPOINT}/tasks/get/to_do",
            params={"task_types": TASK_TYPES},
            headers=SERVER_HEADERS,
            timeout=DEFAULT_TIMEOUT,
        )

        if r.status_code == 404:
            return None, True

        if r.status_code != 200:
            logging.warning(f"Unexpected status getting task to do: HTTP {r.status_code}")
            return None, True

        task = Task(**r.json())
        logging.info(f"Fetched task: {task}")
        return task, True

    except requests.RequestException as e:
        _log_server_connection_error(f"Error getting task to do: {e}")
        return None, False
    except Exception as e:
        logging.error(f"Error parsing task to do: {e}")
        return None, True


def do_task(task: Task) -> None:
    server_session, filmweb_session = _get_worker_sessions()
    tasks_client = Tasks(HEADERS, CORE_ENDPOINT, session=server_session)
    try:
        if task.task_type == TaskTypes.SCRAP_FILMWEB_MOVIE:
            scraper = movie_scrapper(
                headers=HEADERS,
                endpoint_url=CORE_ENDPOINT,
                movie_id=task.task_job,
                session=filmweb_session,
                server_session=server_session,
            )
            success = scraper.scrap(task)

        elif task.task_type == TaskTypes.SCRAP_FILMWEB_SERIES:
            scraper = series_scrapper(
                headers=HEADERS,
                endpoint_url=CORE_ENDPOINT,
                series_id=task.task_job,
                session=filmweb_session,
                server_session=server_session,
            )
            success = scraper.scrap(task)

        elif task.task_type == TaskTypes.SCRAP_FILMWEB_USER_WATCHED_MOVIES:
            scraper = user_watched_movies_scrapper(
                headers=HEADERS,
                endpoint_url=CORE_ENDPOINT,
                session=filmweb_session,
                server_session=server_session,
            )
            success = scraper.scrap(task)

        elif task.task_type == TaskTypes.SCRAP_FILMWEB_USER_WATCHED_SERIES:
            scraper = user_watched_series_scrapper(
                headers=HEADERS,
                endpoint_url=CORE_ENDPOINT,
                session=filmweb_session,
                server_session=server_session,
            )
            success = scraper.scrap(task)

        elif task.task_type in (
            TaskTypes.SCRAP_FILMWEB_USER_WATCHLIST_MOVIES,
            TaskTypes.SCRAP_FILMWEB_USER_WATCHLIST_SERIES,
        ):
            media_type = (
                "film"
                if task.task_type == TaskTypes.SCRAP_FILMWEB_USER_WATCHLIST_MOVIES
                else "serial"
            )
            scraper = user_watchlist_scrapper(
                headers=HEADERS,
                endpoint_url=CORE_ENDPOINT,
                session=filmweb_session,
                server_session=server_session,
                media_type=media_type,
            )
            success = scraper.scrap(task)

        elif task.task_type in (
            TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES,
            TaskTypes.REFRESH_FILMWEB_USER_WATCHED_SERIES,
        ):
            media_type = (
                "film" if task.task_type == TaskTypes.REFRESH_FILMWEB_USER_WATCHED_MOVIES else "serial"
            )
            scraper = user_watched_refresh_scrapper(
                headers=HEADERS,
                endpoint_url=CORE_ENDPOINT,
                session=filmweb_session,
                server_session=server_session,
                media_type=media_type,
            )
            success = scraper.scrap(task)

        else:
            logging.error(f"Unknown task type: {task.task_type}")
            tasks_client.update_task_status(task.task_id, TaskStatus.ERROR)
            return

        if success is False:
            logging.warning(f"Task {task.task_id} ({task.task_type}) failed; marking as error")
            tasks_client.update_task_status(task.task_id, TaskStatus.ERROR)

    except Exception as exc:
        logging.exception(f"Unhandled error executing task {task.task_id} ({task.task_type}): {exc}")
        tasks_client.update_task_status(task.task_id, TaskStatus.ERROR)


def check_connection() -> bool:
    try:
        r = _server_session.get(CORE_ENDPOINT, headers=SERVER_HEADERS, timeout=5)
        return r.status_code == 200
    except requests.RequestException as e:
        logging.warning(f"Error checking connection: {e}")
        return False


def seconds_until_next_periodic_run(now: datetime.datetime | None = None) -> float:
    """Return seconds left until the next full 5-minute clock boundary (00, 05, ... 55)."""
    now = now or datetime.datetime.now()
    minutes_to_next = PERIODIC_SCHEDULER_INTERVAL_MINUTES - (
        now.minute % PERIODIC_SCHEDULER_INTERVAL_MINUTES
    )
    next_run = (now + datetime.timedelta(minutes=minutes_to_next)).replace(
        second=0, microsecond=0
    )
    return max(1.0, (next_run - now).total_seconds())


def recover_stuck_tasks(session: requests.Session | None = None) -> bool:
    http = session or _server_session
    try:
        response = http.get(
            f"{CORE_ENDPOINT}/tasks/update/stuck/{STUCK_TASK_TIMEOUT_MINUTES}",
            headers=SERVER_HEADERS,
            timeout=DEFAULT_TIMEOUT,
        )
    except requests.RequestException as exc:
        _log_server_connection_error(f"Error recovering stuck tasks: {exc}")
        return False

    if response.status_code != 200:
        logging.warning(f"Unexpected status recovering stuck tasks: HTTP {response.status_code}")
        return False
    return True


def stuck_task_recovery(stop_event: threading.Event | None = None) -> None:
    session = requests.Session()
    while stop_event is None or not stop_event.is_set():
        if stop_event is not None:
            if stop_event.wait(STUCK_TASK_RECOVERY_INTERVAL_SECONDS):
                break
        else:
            time.sleep(STUCK_TASK_RECOVERY_INTERVAL_SECONDS)
        recover_stuck_tasks(session)


def start_stuck_task_recovery(stop_event: threading.Event | None = None) -> threading.Thread:
    thread = threading.Thread(
        target=stuck_task_recovery,
        kwargs={"stop_event": stop_event},
        name="filman-stuck-task-recovery",
        daemon=True,
    )
    thread.start()
    return thread


def enqueue_periodic_tasks(session: requests.Session | None = None) -> None:
    """Ask the server to bulk-create the periodic user watched movies/series tasks."""
    http = session or _server_session
    for path in PERIODIC_TASK_PATHS:
        try:
            r = http.get(
                f"{CORE_ENDPOINT}{path}",
                headers=SERVER_HEADERS,
                timeout=DEFAULT_TIMEOUT,
            )
        except requests.RequestException as e:
            _log_server_connection_error(f"Error enqueuing periodic tasks ({path}): {e}")
            continue

        if r.status_code != 200:
            logging.warning(f"Unexpected status enqueuing periodic tasks ({path}): HTTP {r.status_code}")
            continue

        logging.info(f"Enqueued periodic tasks via {path}")


def periodic_scheduler(stop_event: threading.Event | None = None) -> None:
    """Background loop enqueuing periodic tasks on 5-minute clock boundaries."""
    session = requests.Session()
    logging.info("Periodic task scheduler started")
    while stop_event is None or not stop_event.is_set():
        sleep_seconds = seconds_until_next_periodic_run()
        logging.debug(f"Next periodic tasks in {sleep_seconds:.0f}s")

        if stop_event is not None:
            if stop_event.wait(sleep_seconds):
                break
        else:
            time.sleep(sleep_seconds)

        enqueue_periodic_tasks(session)
    logging.info("Periodic task scheduler stopped")


def start_periodic_scheduler(stop_event: threading.Event | None = None) -> threading.Thread:
    """Start the periodic scheduler in a daemon thread so it never blocks the task loop."""
    thread = threading.Thread(
        target=periodic_scheduler,
        kwargs={"stop_event": stop_event},
        name="filman-periodic-scheduler",
        daemon=True,
    )
    thread.start()
    return thread


def _collect_finished_workers(workers: set[Future]) -> set[Future]:
    finished = {worker for worker in workers if worker.done()}
    for worker in finished:
        try:
            worker.result()
        except Exception as exc:
            logging.error(f"Worker escaped task error handling: {exc}")
    return finished


def _pick_person_interactive(people: list[dict]) -> str:
    if not people:
        raise SystemExit("Brak użytkowników w bazie danych (tabela filmweb_user_mapping).")
    print("Dostępne osoby w bazie:")
    for idx, p in enumerate(people, start=1):
        print(f"  [{idx}] {p['filmweb_id']} (filmy: {p['movies_count']}, seriale: {p['series_count']})")
    choice = input("Wybierz numer lub wpisz filmweb_id osoby: ").strip()
    if choice.isdigit():
        pos = int(choice) - 1
        if 0 <= pos < len(people):
            return str(people[pos]["filmweb_id"])
    return choice


def run_summary_cli(argv: list[str] | None = None) -> int:
    import argparse
    from filman_reports.summary_export import export_summary
    from filman_reports.summary_service import compute_summary, list_people, load_watched_pairs

    parser = argparse.ArgumentParser(prog="filman summary", description="Generator raportu wspólnego oglądania")
    parser.add_argument("--person", help="filmweb_id drugiej osoby")
    parser.add_argument("--me", help="filmweb_id pierwszej osoby (domyślnie FILMAN_ME lub inna osoba z bazy)")
    parser.add_argument("--period", choices=["last_year", "all"], default="last_year", help="Zakres czasu")
    parser.add_argument("--from", dest="date_from", help="Data początkowa YYYY-MM-DD")
    parser.add_argument("--to", dest="date_to", help="Data końcowa YYYY-MM-DD")
    parser.add_argument("--out-dir", default="output", help="Katalog wyjściowy (domyślnie: output)")
    args = parser.parse_args(argv)

    people = list_people()
    person_b = args.person or _pick_person_interactive(people)
    person_a = args.me or os.environ.get("FILMAN_ME")
    if not person_a:
        others = [p["filmweb_id"] for p in people if p["filmweb_id"] != person_b]
        if not others:
            raise SystemExit("Nie znaleziono drugiej osoby w bazie. Użyj --me.")
        person_a = str(others[0])

    pairs = load_watched_pairs(person_a, person_b)
    summary = compute_summary(
        pairs,
        person_a=person_a,
        person_b=person_b,
        period=args.period,
        date_from=args.date_from,
        date_to=args.date_to,
    )
    html_path, png_path = export_summary(summary, out_dir=args.out_dir)
    print(f"HTML: {html_path}")
    print(f"PNG:  {png_path}")
    return 0


def main():
    logging.info("Program started")

    recover_stuck_tasks()
    start_periodic_scheduler()
    start_stuck_task_recovery()

    wait_time = BASE_WAIT_SECONDS
    executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="filman-worker")
    workers: set[Future] = set()

    try:
        while True:
            workers.difference_update(_collect_finished_workers(workers))
            if len(workers) >= MAX_WORKERS:
                wait(workers, return_when=FIRST_COMPLETED)
                continue

            logging.debug("Fetching tasks from endpoint")
            task, server_reachable = get_task_to_do()

            if not server_reachable:
                wait_time = min(wait_time * 2, MAX_BACKOFF_SECONDS)
                time.sleep(wait_time)
                continue

            wait_time = BASE_WAIT_SECONDS
            if task is None:
                logging.debug("No tasks to do")
                time.sleep(TASK_POLL_INTERVAL_SECONDS)
                continue

            workers.add(executor.submit(do_task, task))
    finally:
        executor.shutdown(wait=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "summary":
        raise SystemExit(run_summary_cli(sys.argv[2:]))

    while not check_connection():
        logging.warning("Connection not established, retrying in 5 seconds")
        time.sleep(5)

    logging.info("Connection established")

    main()
