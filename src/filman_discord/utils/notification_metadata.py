import datetime
import logging

METADATA_WAIT_SECONDS = 600


def _parse_datetime(value) -> datetime.datetime | None:
    if isinstance(value, datetime.datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.datetime.fromisoformat(value)
    except ValueError:
        return None


def should_wait_for_metadata(
    media: dict,
    task_created,
    now: datetime.datetime | None = None,
    timeout_seconds: int = METADATA_WAIT_SECONDS,
) -> bool:
    """Return True when a notification should wait for crawler metadata."""
    if not isinstance(media, dict):
        return False

    if media.get("metadata_updated_at") is not None or media.get("year") is not None:
        return False

    created = _parse_datetime(task_created)
    if created is None:
        return False

    now = now or datetime.datetime.now(tz=created.tzinfo)
    if now.tzinfo is None and created.tzinfo is not None:
        now = now.replace(tzinfo=created.tzinfo)
    elif now.tzinfo is not None and created.tzinfo is None:
        now = now.replace(tzinfo=None)

    try:
        elapsed = (now - created).total_seconds()
    except TypeError:
        logging.warning("Could not compare task_created with current time")
        return False

    return elapsed < timeout_seconds
