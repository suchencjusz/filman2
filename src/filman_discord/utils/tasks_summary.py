from datetime import datetime

COLOUR_OK = 0x00C853
COLOUR_WARN = 0xFFC200
COLOUR_ALERT = 0xFF0000


def _format_task_line(task: dict) -> str:
    created = task.get("task_created")
    if isinstance(created, str):
        try:
            created = datetime.fromisoformat(created).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            created = created[:16]
    elif isinstance(created, datetime):
        created = created.strftime("%Y-%m-%d %H:%M")
    else:
        created = "?"

    job = str(task.get("task_job", ""))
    if len(job) > 40:
        job = job[:37] + "..."

    return f"`#{task.get('task_id')}` **{task.get('task_type')}** `{job}` ({created})"


def _format_task_list(tasks: list[dict], max_items: int = 10) -> str:
    if not tasks:
        return "_brak_"
    lines = [_format_task_line(task) for task in tasks[:max_items]]
    if len(tasks) > max_items:
        lines.append(f"… i {len(tasks) - max_items} więcej")
    return "\n".join(lines)


def _truncate_field(value: str, limit: int = 1024) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _format_seconds(seconds: int | None) -> str:
    if seconds is None:
        return "—"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} min {rest} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min"


def _format_minutes(minutes: float | None) -> str:
    if minutes is None:
        return "—"
    if minutes < 1:
        return f"{int(minutes * 60)} s"
    return f"~{minutes:.1f} min"


def _format_type_counts(by_type: dict[str, int]) -> str:
    lines = [f"**{task_type}**: {count}" for task_type, count in by_type.items() if count]
    return "\n".join(lines) or "_brak_"


def _format_general(data: dict) -> str:
    by_status = data.get("by_status", {})
    health = data.get("health", {})
    rate = health.get("tasks_per_minute") or 0.0
    lines = [
        f"**Razem:** {data.get('total', 0)}",
        f"**queued:** {by_status.get('queued', 0)} · **running:** {by_status.get('running', 0)} · "
        f"**completed:** {by_status.get('completed', 0)} · **error:** {by_status.get('error', 0)}",
        f"**Ukończone 15m:** {health.get('completed_last_15m', 0)} · "
        f"**60m:** {health.get('completed_last_60m', 0)}",
        f"**Tempo:** {rate:.2f} zad./min · **ETA:** {_format_minutes(health.get('eta_minutes'))}",
    ]
    if health.get("stalled"):
        lines.append("**Stalled:** TAK — crawler nie pobiera zadań")
    return "\n".join(lines)


def _format_problems(data: dict) -> str:
    ghost = data.get("ghost_tasks", {})
    health = data.get("health", {})
    lines = []
    orphan = int(ghost.get("orphan_notifications", 0) or 0)
    unscraped = int(ghost.get("unscraped_media_without_task", 0) or 0)
    unknown = int(ghost.get("unknown_or_legacy_tasks", 0) or 0)
    if orphan:
        lines.append(f"**Orphan notifications:** {orphan}")
        for example in ghost.get("orphan_notification_examples", [])[:5]:
            lines.append(
                f"  `#{example.get('task_id')}` media `{example.get('media_id')}` "
                f"({example.get('media_type')})"
            )
    if unscraped:
        lines.append(f"**Unscraped media bez taska:** {unscraped}")
    if unknown:
        lines.append(f"**Nieobsługiwane aktywne taski:** {unknown}")
    stuck = int(health.get("stuck_running_count", 0) or 0)
    if stuck:
        longest = _format_seconds(health.get("stuck_running_longest_seconds"))
        lines.append(f"**Stuck running:** {stuck} (najdłużej {longest})")
    return "\n".join(lines) or "_Brak wykrytych problemów._"


def _format_queue(data: dict, max_active: int) -> str:
    running = data.get("running", [])
    queued = data.get("queued", [])
    health = data.get("health", {})
    queued_by_type: dict[str, int] = {}
    for task in queued:
        task_type = str(task.get("task_type"))
        queued_by_type[task_type] = queued_by_type.get(task_type, 0) + 1

    lines = [f"**Running ({len(running)}):**", _format_task_list(running, max_active)]
    lines.append(f"**Queued ({len(queued)}):**")
    lines.append(_format_type_counts(queued_by_type))
    lines.append(
        "**Najstarsze queued:** "
        f"priorytet {_format_seconds(health.get('oldest_queued_priority_age_seconds'))} · "
        f"scrap {_format_seconds(health.get('oldest_queued_scrap_age_seconds'))}"
    )
    return "\n".join(lines)


def _format_recent_errors(data: dict) -> str:
    errors = data.get("health", {}).get("recent_errors", [])
    return _format_task_list(errors, 3) if errors else "_Brak błędów._"


def _format_oldest_newest(data: dict) -> str:
    oldest = data.get("oldest", [])
    newest = data.get("newest", [])
    return (
        "**3 najstarsze:**\n"
        f"{_format_task_list(oldest, 3)}\n\n"
        "**3 najnowsze:**\n"
        f"{_format_task_list(newest, 3)}"
    )


def format_tasks_summary(data: dict, max_active: int = 10) -> list[tuple[str, str]]:
    """Return (field name, value) pairs for the tasks summary embed."""
    fields = [
        ("Stan ogólny i tempo/ETA", _format_general(data)),
        ("Wykryte problemy / widmo-taski", _format_problems(data)),
        ("Aktywne / kolejka wg typów", _format_queue(data, max_active)),
        ("Ostatnie błędy", _format_recent_errors(data)),
        ("3 najstarsze i 3 najnowsze zadania", _format_oldest_newest(data)),
    ]
    return [(name, _truncate_field(value)) for name, value in fields]


def tasks_summary_embed_state(data: dict) -> tuple[int, str]:
    """Return (colour, title) for the tasks summary embed based on queue state."""
    health = data.get("health", {})
    ghost = data.get("ghost_tasks", {})
    queued = data.get("queued", [])

    stalled = bool(health.get("stalled"))
    stuck = int(health.get("stuck_running_count", 0) or 0)
    orphan = int(ghost.get("orphan_notifications", 0) or 0)
    if stalled or stuck > 0 or orphan > 0:
        return COLOUR_ALERT, "`Filman` - zadania (ALERT)"

    priority_age = health.get("oldest_queued_priority_age_seconds")
    scrap_age = health.get("oldest_queued_scrap_age_seconds")
    eta = health.get("eta_minutes")
    if (
        len(queued) >= 20
        or (priority_age is not None and priority_age > 600)
        or (scrap_age is not None and scrap_age > 600)
        or (eta is not None and eta > 30)
    ):
        return COLOUR_WARN, "`Filman` - zadania (UWAGA)"

    return COLOUR_OK, "`Filman` - zadania (OK)"
