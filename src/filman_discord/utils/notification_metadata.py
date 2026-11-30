import re

# Base FilmWebMedia rows are created as "Media #<id>" placeholders by
# filman_server.database.crud._ensure_base_media before the crawler fills them in.
_STUB_TITLE_PATTERN = re.compile(r"^Media #\d+$")


def _has_stub_title(media: dict) -> bool:
    title = media.get("title")
    return isinstance(title, str) and _STUB_TITLE_PATTERN.match(title) is not None


def should_wait_for_metadata(media: dict) -> bool:
    """Return True while a notification has to wait for crawler metadata.

    There is no timeout: the task is requeued until the media record contains the
    full metadata fetched by the crawler, i.e. ``metadata_updated_at`` is set and the
    title is a real one instead of the ``Media #<id>`` stub.
    """
    if not isinstance(media, dict):
        return False

    if media.get("metadata_updated_at") is None:
        return True

    return _has_stub_title(media)

