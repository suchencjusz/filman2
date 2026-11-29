import datetime

from filman_discord.utils.notification_metadata import should_wait_for_metadata


def test_should_wait_when_metadata_missing_and_task_is_young():
    created = datetime.datetime(2026, 11, 29, 12, 0, 0)
    now = created + datetime.timedelta(minutes=5)

    assert should_wait_for_metadata({}, created, now=now) is True


def test_should_not_wait_after_ten_minutes():
    created = datetime.datetime(2026, 11, 29, 12, 0, 0)
    now = created + datetime.timedelta(minutes=10)

    assert should_wait_for_metadata({}, created, now=now) is False


def test_should_not_wait_when_metadata_is_ready():
    created = datetime.datetime(2026, 11, 29, 12, 0, 0)
    now = created + datetime.timedelta(minutes=1)

    assert should_wait_for_metadata({"year": 1999}, created, now=now) is False
    assert should_wait_for_metadata({"metadata_updated_at": "2026-11-29T12:00:00"}, created, now=now) is False
