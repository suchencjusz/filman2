import inspect

import filman_discord.utils.notification_metadata as notification_metadata
from filman_discord.utils.notification_metadata import should_wait_for_metadata

READY_METADATA = "2026-11-29T12:00:00"


def test_should_wait_while_metadata_is_missing():
    assert should_wait_for_metadata({}) is True
    assert should_wait_for_metadata({"id": 628}) is True
    assert should_wait_for_metadata({"id": 628, "metadata_updated_at": None}) is True


def test_should_wait_when_only_a_partial_record_exists():
    # a year alone is not full metadata - the crawler has not filled the record yet
    assert should_wait_for_metadata({"id": 628, "year": 1999, "metadata_updated_at": None}) is True


def test_should_wait_for_stub_media_title():
    assert should_wait_for_metadata({"id": 628, "title": "Media #628"}) is True
    assert (
        should_wait_for_metadata(
            {"id": 628, "title": "Media #628", "metadata_updated_at": READY_METADATA}
        )
        is True
    )


def test_should_not_wait_when_metadata_is_ready():
    assert (
        should_wait_for_metadata(
            {"id": 628, "title": "Matrix", "year": 1999, "metadata_updated_at": READY_METADATA}
        )
        is False
    )


def test_should_not_treat_real_titles_as_stubs():
    assert (
        should_wait_for_metadata(
            {"id": 628, "title": "Media #628 dokument", "metadata_updated_at": READY_METADATA}
        )
        is False
    )
    assert (
        should_wait_for_metadata(
            {"id": 628, "title": "Matrix 2", "metadata_updated_at": READY_METADATA}
        )
        is False
    )


def test_should_not_wait_for_non_dict_media():
    assert should_wait_for_metadata(None) is False
    assert should_wait_for_metadata("media") is False
    assert should_wait_for_metadata([]) is False


def test_should_wait_does_not_depend_on_task_age():
    # there is no timeout anymore, so task_created is not part of the contract
    assert list(inspect.signature(should_wait_for_metadata).parameters) == ["media"]
    assert not hasattr(notification_metadata, "METADATA_WAIT_SECONDS")


