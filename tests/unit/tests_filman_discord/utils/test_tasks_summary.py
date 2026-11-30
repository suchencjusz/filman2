from datetime import datetime

from filman_discord.utils.tasks_summary import (
    COLOUR_ALERT,
    COLOUR_OK,
    COLOUR_WARN,
    format_tasks_summary,
    tasks_summary_embed_state,
)


def _task(task_id, task_type, job, created):
    return {
        "task_id": task_id,
        "task_type": task_type,
        "task_job": job,
        "task_created": created,
    }


def _summary(**overrides):
    data = {
        "total": 0,
        "by_status": {"queued": 0, "running": 0, "completed": 0, "error": 0},
        "by_type": {},
        "running": [],
        "queued": [],
        "oldest": [],
        "newest": [],
        "ghost_tasks": {
            "orphan_notifications": 0,
            "orphan_notification_examples": [],
            "unscraped_media_without_task": 0,
            "unknown_or_legacy_tasks": 0,
        },
        "health": {
            "stuck_running_count": 0,
            "stuck_running_longest_seconds": None,
            "oldest_queued_priority_age_seconds": None,
            "oldest_queued_scrap_age_seconds": None,
            "completed_last_15m": 0,
            "completed_last_60m": 0,
            "tasks_per_minute": 0.0,
            "eta_minutes": None,
            "stalled": False,
            "recent_errors": [],
        },
    }
    data.update(overrides)
    return data


def test_format_tasks_summary_groups_fields():
    fields = format_tasks_summary(_summary(total=3))
    assert [name for name, _ in fields] == [
        "Stan ogólny i tempo/ETA",
        "Wykryte problemy / widmo-taski",
        "Aktywne / kolejka wg typów",
        "Ostatnie błędy",
        "3 najstarsze i 3 najnowsze zadania",
    ]


def test_format_tasks_summary_uses_placeholders_for_empty_data():
    fields = dict(format_tasks_summary({}))
    assert "**Razem:** 0" in fields["Stan ogólny i tempo/ETA"]
    assert fields["Wykryte problemy / widmo-taski"] == "_Brak wykrytych problemów._"
    assert fields["Ostatnie błędy"] == "_Brak błędów._"
    assert "Running (0):" in fields["Aktywne / kolejka wg typów"]


def test_format_tasks_summary_reports_problems_and_rate():
    data = _summary(
        total=5,
        by_status={"queued": 2, "running": 1, "completed": 2, "error": 0},
        running=[_task(2, "scrap_filmweb_movie", "movie-2", "2026-01-01T12:01:00")],
        queued=[
            _task(1, "scrap_filmweb_movie", "movie-1", "2026-01-01T12:00:00"),
            _task(3, "scrap_filmweb_series", "series-1", "2026-01-01T12:02:00"),
        ],
        ghost_tasks={
            "orphan_notifications": 1,
            "orphan_notification_examples": [
                {"task_id": 9, "media_id": 628, "media_type": "film"}
            ],
            "unscraped_media_without_task": 3,
            "unknown_or_legacy_tasks": 1,
        },
        health={
            "stuck_running_count": 1,
            "stuck_running_longest_seconds": 1200,
            "oldest_queued_priority_age_seconds": 60,
            "oldest_queued_scrap_age_seconds": 120,
            "completed_last_15m": 2,
            "completed_last_60m": 5,
            "tasks_per_minute": 0.13,
            "eta_minutes": 15.4,
            "stalled": False,
            "recent_errors": [_task(4, "scrap_filmweb_series", "error-job", "2026-01-01T11:00:00")],
        },
    )
    fields = dict(format_tasks_summary(data))

    assert "media `628`" in fields["Wykryte problemy / widmo-taski"]
    assert "Stuck running" in fields["Wykryte problemy / widmo-taski"]
    assert "0.13 zad./min" in fields["Stan ogólny i tempo/ETA"]
    assert "~15.4 min" in fields["Stan ogólny i tempo/ETA"]
    assert "**scrap_filmweb_movie**: 1" in fields["Aktywne / kolejka wg typów"]
    assert "priorytet 1 min 0 s" in fields["Aktywne / kolejka wg typów"]
    assert "error-job" in fields["Ostatnie błędy"]


def test_format_tasks_summary_truncates_active_lists():
    data = _summary(
        running=[
            _task(i, "scrap_filmweb_movie", f"job-{i}", "2026-01-01T12:00:00")
            for i in range(12)
        ]
    )
    fields = dict(format_tasks_summary(data, max_active=10))
    assert "… i 2 więcej" in fields["Aktywne / kolejka wg typów"]


def test_format_tasks_summary_limits_oldest_and_newest_to_three():
    tasks = [_task(i, "scrap_filmweb_movie", f"job-{i}", "2026-01-01T12:00:00") for i in range(6)]
    fields = dict(format_tasks_summary(_summary(total=6, oldest=tasks, newest=tasks)))
    assert fields["3 najstarsze i 3 najnowsze zadania"].count("… i 3 więcej") == 2


def test_format_tasks_summary_shortens_long_jobs_and_handles_bad_timestamps():
    data = _summary(
        total=3,
        running=[
            _task(1, "scrap_filmweb_movie", "x" * 60, "2026-01-01T12:00:00"),
            _task(2, "scrap_filmweb_movie", "short", None),
            _task(3, "scrap_filmweb_movie", "short", "not-a-date"),
        ],
    )
    value = dict(format_tasks_summary(data))["Aktywne / kolejka wg typów"]
    assert "x" * 60 not in value
    assert "x" * 37 + "..." in value
    assert "(2026-01-01 12:00)" in value
    assert "(?)" in value
    assert "(not-a-date)" in value


def test_format_task_line_accepts_datetime_objects():
    created = datetime(2026, 1, 1, 12, 30)
    data = _summary(total=1, running=[_task(1, "scrap_filmweb_movie", "628", created)])
    value = dict(format_tasks_summary(data))["Aktywne / kolejka wg typów"]
    assert "`#1` **scrap_filmweb_movie** `628` (2026-01-01 12:30)" in value


def test_format_tasks_summary_field_limit():
    data = _summary(
        running=[
            _task(i, "scrap_filmweb_user_watched_movies", "x" * 200, "2026-01-01T12:00:00")
            for i in range(50)
        ]
    )
    for _, value in format_tasks_summary(data, max_active=50):
        assert len(value) <= 1024


def test_embed_state_green_when_clean():
    colour, title = tasks_summary_embed_state(_summary())
    assert colour == COLOUR_OK
    assert "OK" in title


def test_embed_state_red_on_stalled():
    data = _summary()
    data["health"]["stalled"] = True
    colour, title = tasks_summary_embed_state(data)
    assert colour == COLOUR_ALERT
    assert "ALERT" in title


def test_embed_state_red_on_stuck_and_orphan():
    stuck = _summary()
    stuck["health"]["stuck_running_count"] = 1
    assert tasks_summary_embed_state(stuck)[0] == COLOUR_ALERT

    orphan = _summary()
    orphan["ghost_tasks"]["orphan_notifications"] = 1
    assert tasks_summary_embed_state(orphan)[0] == COLOUR_ALERT


def test_embed_state_yellow_on_backlog():
    old_priority = _summary()
    old_priority["health"]["oldest_queued_priority_age_seconds"] = 1200
    assert tasks_summary_embed_state(old_priority)[0] == COLOUR_WARN

    high_eta = _summary()
    high_eta["health"]["eta_minutes"] = 60
    assert tasks_summary_embed_state(high_eta)[0] == COLOUR_WARN

    big_queue = _summary(
        queued=[
            _task(i, "scrap_filmweb_movie", str(i), "2026-01-01T12:00:00")
            for i in range(20)
        ]
    )
    assert tasks_summary_embed_state(big_queue)[0] == COLOUR_WARN

