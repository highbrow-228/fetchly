# Standard library imports
import asyncio
import contextlib
import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Third-party imports
import pytest
import structlog

# Local imports
from fetchly.extractors.enums import Result
from fetchly.telemetry import setup_logging
from fetchly.telemetry.config import telemetry_settings
from fetchly.telemetry.trace import job_trace


@contextlib.contextmanager
def _logging_set_up() -> Iterator[Any]:
    """A logger of the real logging setup, which is undone at the end."""
    root = logging.getLogger()
    handlers, level = root.handlers, root.level

    try:
        setup_logging("info")
        # A cached logger would outlive the reset
        structlog.configure(cache_logger_on_first_use=False)
        yield structlog.stdlib.get_logger("test")
    finally:
        structlog.reset_defaults()
        root.handlers = handlers
        root.setLevel(level)


def test_event_keeps_its_fields_as_json_without_the_own_columns() -> None:
    with (
        _logging_set_up() as log,
        job_trace() as events,
        structlog.contextvars.bound_contextvars(job_id="job-1", attempt=2),
    ):
        log.warning(
            "extractor_failed",
            exit_code=0,
            error=None,
            result=Result.NO_MEDIA,
            at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
            cause=ValueError("boom"),
            items=[{"path": Path("/media/001.mp4")}],
        )

    assert [(event.level, event.event, event.fields) for event in events] == [
        (
            "warning",
            "extractor_failed",
            {
                "exit_code": 0,
                "error": None,
                "result": "no_media",
                "at": "2026-01-02 03:04:05+00:00",
                "cause": "boom",
                "items": [{"path": "/media/001.mp4"}],
            },
        )
    ]


def test_logged_exception_is_an_error_with_its_traceback() -> None:
    with _logging_set_up() as log, job_trace() as events:
        try:
            raise ValueError("boom")
        except ValueError:
            log.exception("cache_write_failed")

    assert [(event.level, event.event) for event in events] == [
        ("error", "cache_write_failed")
    ]
    lines = events[0].fields["exception"].splitlines()
    assert (lines[0], lines[-1]) == (
        "Traceback (most recent call last):",
        "ValueError: boom",
    )


def test_text_over_the_limit_is_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(telemetry_settings, "trace_max_value_length", 5)

    with _logging_set_up() as log, job_trace() as events:
        log.info("job_finished", whole="12345", cut="123456")

    assert [event.fields for event in events] == [
        {"whole": "12345", "cut": "12345"}
    ]


def test_events_over_the_limit_of_a_block_are_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(telemetry_settings, "trace_max_events", 2)

    with _logging_set_up() as log:
        with job_trace() as first:
            log.info("one")
            log.info("two")
            log.info("three")
        with job_trace() as second:
            log.info("four")

    assert [event.event for event in first] == ["one", "two"]
    assert [event.event for event in second] == ["four"]


def test_event_goes_only_to_the_innermost_open_block() -> None:
    with _logging_set_up() as log:
        log.info("before")
        with job_trace() as outer:
            log.info("outer")
            with job_trace() as inner:
                log.info("inner")
            log.info("outer again")
        log.info("after")

    assert [event.event for event in outer] == ["outer", "outer again"]
    assert [event.event for event in inner] == ["inner"]


def test_jobs_running_at_once_keep_their_events_apart() -> None:
    async def job(log: Any, name: str) -> list[str]:
        async def step() -> None:
            log.info(f"{name} in a task")

        with job_trace() as events:
            log.info(f"{name} started")
            # Lets the other job in while this block is open
            await asyncio.sleep(0)
            await asyncio.create_task(step())

        return [event.event for event in events]

    async def both(log: Any) -> list[list[str]]:
        return await asyncio.gather(job(log, "first"), job(log, "second"))

    with _logging_set_up() as log:
        collected = asyncio.run(both(log))

    assert collected == [
        ["first started", "first in a task"],
        ["second started", "second in a task"],
    ]


def test_traced_event_is_still_printed_whole(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(telemetry_settings, "trace_max_value_length", 5)

    with (
        _logging_set_up() as log,
        job_trace(),
        structlog.contextvars.bound_contextvars(job_id="job-1", attempt=2),
    ):
        log.info("job_finished", detail="123456")

    printed = json.loads(capsys.readouterr().out)
    del printed["timestamp"]
    assert printed == {
        "event": "job_finished",
        "level": "info",
        "logger": "test",
        "job_id": "job-1",
        "attempt": 2,
        "detail": "123456",
    }
