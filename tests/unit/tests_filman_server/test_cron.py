from unittest.mock import patch

import pytest
import requests

from filman_server.cron import Cron


@pytest.fixture
def cron():
    return Cron()


@patch("filman_server.cron.requests.get")
def test_tasks_new_scrap_filmweb_users_series(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_new_scrap_filmweb_users_series()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/scrap/filmweb/users/series", timeout=10)


@patch("filman_server.cron.requests.get")
def test_tasks_new_scrap_filmweb_series(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_new_scrap_filmweb_series()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/scrap/filmweb/series", timeout=10)


@patch("filman_server.cron.requests.get")
def test_tasks_new_scrap_filmweb_users_movies(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_new_scrap_filmweb_users_movies()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/scrap/filmweb/users/movies", timeout=10)


@patch("filman_server.cron.requests.get")
def test_tasks_new_scrap_filmweb_movies(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_new_scrap_filmweb_movies()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/scrap/filmweb/movies", timeout=10)


@patch("filman_server.cron.requests.get")
def test_tasks_new_scrap_filmweb_users_watchlist_movies(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_new_scrap_filmweb_users_watchlist_movies()
    mock_get.assert_called_once_with(
        "http://localhost:8000/tasks/new/scrap/filmweb/users/watchlist/movies", timeout=10
    )


@patch("filman_server.cron.requests.get")
def test_tasks_new_scrap_filmweb_users_watchlist_series(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_new_scrap_filmweb_users_watchlist_series()
    mock_get.assert_called_once_with(
        "http://localhost:8000/tasks/new/scrap/filmweb/users/watchlist/series", timeout=10
    )


@patch("filman_server.cron.requests.get")
def test_tasks_refresh_filmweb_users_movies(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_refresh_filmweb_users_movies()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/refresh/filmweb/users/movies", timeout=10)


@patch("filman_server.cron.requests.get")
def test_tasks_refresh_filmweb_users_series(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_refresh_filmweb_users_series()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/refresh/filmweb/users/series", timeout=10)


@patch("filman_server.cron.requests.get")
def test_tasks_update_stuck_tasks(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_update_stuck_tasks()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/update/stuck/30", timeout=10)


@patch("filman_server.cron.requests.get")
def test_tasks_update_old_tasks(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_update_old_tasks()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/update/old/20", timeout=10)


# test exceptions execute_task
@patch("filman_server.cron.requests.get")
@patch("filman_server.cron.logging.info")
def test_execute_task_success(mock_logging_info, mock_get):
    mock_get.return_value.status_code = 200

    Cron.execute_task("http://localhost:8000/tasks/new/scrap/filmweb/users/series", "test_task")

    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/scrap/filmweb/users/series", timeout=10)
    mock_logging_info.assert_called_once_with("Executed test_task: 200")


@patch("filman_server.cron.requests.get", side_effect=requests.exceptions.Timeout)
@patch("filman_server.cron.logging.error")
def test_execute_task_timeout(mock_logging_error, mock_get):
    Cron.execute_task("http://localhost:8000/tasks/new/scrap/filmweb/users/series", "test_task")

    mock_logging_error.assert_called_once_with("Timeout occurred while executing test_task")


@patch(
    "filman_server.cron.requests.get",
    side_effect=requests.exceptions.RequestException("Connection error"),
)
@patch("filman_server.cron.logging.error")
def test_execute_task_exception(mock_logging_error, mock_get):
    Cron.execute_task("http://localhost:8000/tasks/new/scrap/filmweb/users/series", "test_task")

    mock_logging_error.assert_called_once_with("An error occurred while executing test_task: Connection error")


# test start function
@patch("filman_server.cron.Thread")
def test_start(mock_thread, cron, monkeypatch):
    monkeypatch.setattr(Cron, "_started", False)
    cron.start()
    mock_thread.assert_called_once_with(target=cron.schedule_tasks, daemon=True, name="filman-cron")
    assert mock_thread.return_value.start.called


@patch("filman_server.cron.requests.get")
def test_tasks_sync_filmweb_users_movies(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_sync_filmweb_users_movies()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/sync/filmweb/users/movies", timeout=10)


@patch("filman_server.cron.requests.get")
def test_tasks_sync_filmweb_users_series(mock_get):
    mock_get.return_value.status_code = 200
    Cron.tasks_sync_filmweb_users_series()
    mock_get.assert_called_once_with("http://localhost:8000/tasks/new/sync/filmweb/users/series", timeout=10)


def test_full_sync_runs_every_second_day():
    import datetime

    start = datetime.date(2026, 12, 18)
    due = [Cron.full_sync_due(start + datetime.timedelta(days=offset)) for offset in range(6)]
    assert due.count(True) == 3
    assert due in ([True, False] * 3, [False, True] * 3)


@patch("filman_server.cron.requests.get")
def test_full_sync_if_due_queues_both_media_types(mock_get, monkeypatch):
    mock_get.return_value.status_code = 200
    monkeypatch.setattr(Cron, "full_sync_due", staticmethod(lambda today=None: True))
    Cron.tasks_sync_filmweb_users_if_due()
    called = [call.args[0] for call in mock_get.call_args_list]
    assert called == [
        "http://localhost:8000/tasks/new/sync/filmweb/users/movies",
        "http://localhost:8000/tasks/new/sync/filmweb/users/series",
    ]


@patch("filman_server.cron.requests.get")
def test_full_sync_if_not_due_does_nothing(mock_get, monkeypatch):
    monkeypatch.setattr(Cron, "full_sync_due", staticmethod(lambda today=None: False))
    Cron.tasks_sync_filmweb_users_if_due()
    mock_get.assert_not_called()


def _status(code):
    response = requests.Response()
    response.status_code = code
    return response


@patch("filman_server.cron.requests.get")
def test_startup_tasks_queue_everything_once_then_cancel(mock_get):
    import schedule

    mock_get.return_value = _status(200)

    assert Cron.tasks_on_startup() is schedule.CancelJob
    called = [call.args[0] for call in mock_get.call_args_list]
    assert called == [
        "http://localhost:8000/tasks/new/scrap/filmweb/users/movies",
        "http://localhost:8000/tasks/new/scrap/filmweb/users/series",
        "http://localhost:8000/tasks/new/scrap/filmweb/users/watchlist/movies",
        "http://localhost:8000/tasks/new/scrap/filmweb/users/watchlist/series",
        "http://localhost:8000/tasks/new/sync/filmweb/users/movies",
        "http://localhost:8000/tasks/new/sync/filmweb/users/series",
    ]


@patch("filman_server.cron.requests.get")
def test_startup_tasks_retry_while_server_is_not_up(mock_get):
    mock_get.side_effect = requests.exceptions.ConnectionError("not listening yet")
    assert Cron.tasks_on_startup() is None

    mock_get.side_effect = None
    mock_get.return_value = _status(500)
    assert Cron.tasks_on_startup() is None


def test_startup_job_runs_once_shortly_after_start_and_is_removed():
    import datetime as dt

    import schedule
    from freezegun import freeze_time

    import filman_server.cron as cron_mod

    class _Stop(BaseException):
        pass

    def _stop(_seconds):
        raise _Stop

    with freeze_time("2026-12-18 10:07:00") as frozen, patch.object(cron_mod.time, "sleep", _stop), patch.object(
        Cron, "execute_task", return_value=True
    ) as execute:
        cron = Cron()
        cron.schedule = schedule.Scheduler()
        with pytest.raises(_Stop):
            cron.schedule_tasks()
        assert execute.call_count == 0  # nothing runs before the HTTP server is up

        startup_jobs = [j for j in cron.schedule.jobs if j.job_func.__name__ == "tasks_on_startup"]
        assert len(startup_jobs) == 1
        assert startup_jobs[0].next_run == dt.datetime(2026, 12, 18, 10, 7, 30)

        frozen.tick(dt.timedelta(seconds=31))
        cron.schedule.run_pending()
        assert execute.call_count == len(cron_mod.STARTUP_TASK_PATHS)
        assert not [j for j in cron.schedule.jobs if j.job_func.__name__ == "tasks_on_startup"]


def test_cron_thread_starts_only_once_per_process(monkeypatch):
    monkeypatch.setattr(Cron, "_started", False)
    with patch("filman_server.cron.Thread") as thread:
        assert Cron().start() is True
        assert Cron().start() is False
    thread.assert_called_once()
    thread.return_value.start.assert_called_once()


def _scheduled_jobs_at(start: str):
    """Register all cron jobs on a fresh scheduler with the clock frozen at ``start``."""
    import schedule
    from freezegun import freeze_time

    import filman_server.cron as cron_mod

    class _Stop(BaseException):
        pass

    def _stop(_seconds):
        raise _Stop

    with freeze_time(start), patch.object(cron_mod.time, "sleep", _stop):
        cron = Cron()
        cron.schedule = schedule.Scheduler()
        with pytest.raises(_Stop):
            cron.schedule_tasks()
    return cron.schedule.jobs


def _next_runs(jobs, func_name):
    return sorted(j.next_run for j in jobs if j.job_func.__name__ == func_name)


@pytest.mark.parametrize("start", ["2026-12-18 10:07:00", "2026-12-18 11:20:00"])
def test_refresh_and_metadata_are_pinned_to_the_clock_not_the_start_time(start):
    import datetime as dt

    jobs = _scheduled_jobs_at(start)
    day = dt.datetime(2026, 12, 18)

    for name in ("tasks_refresh_filmweb_users_movies", "tasks_refresh_filmweb_users_series"):
        runs = _next_runs(jobs, name)
        assert len(runs) == 12  # every even hour
        assert runs[0] == (day.replace(hour=10, minute=15) if start.endswith("10:07:00") else day.replace(hour=12, minute=15))
        assert all(run.minute == 15 and run.hour % 2 == 0 for run in runs)

    for name in ("tasks_new_scrap_filmweb_movies", "tasks_new_scrap_filmweb_series"):
        runs = _next_runs(jobs, name)
        assert len(runs) == 4
        assert runs[0] == day.replace(hour=12, minute=45)
        assert {(run.hour, run.minute) for run in runs} == {(0, 45), (6, 45), (12, 45), (18, 45)}


def test_only_short_housekeeping_jobs_use_intervals():
    # Hour/day intervals would restart counting on every process start.
    jobs = _scheduled_jobs_at("2026-12-18 10:07:00")
    interval_jobs = {j.job_func.__name__ for j in jobs if j.at_time is None}
    assert interval_jobs == {"tasks_on_startup", "tasks_update_stuck_tasks", "tasks_update_old_tasks"}
    assert all(j.unit in ("seconds", "minutes") for j in jobs if j.at_time is None)
