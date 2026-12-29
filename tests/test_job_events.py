# Standard library imports
import asyncio
import contextlib
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from typing import Any

# Third-party imports
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

# Local imports
from fetchly.db import JobEventRepository
from fetchly.db.models import JobEventFilter
from fetchly.domain.models import LogEvent

_STORY = "https://www.instagram.com/stories/some_user/3141592653589793238"

_TABLE = """
CREATE TABLE job_events (
    id INTEGER PRIMARY KEY,
    created_at TIMESTAMP,
    job_id TEXT,
    attempt INTEGER,
    chat_id INTEGER,
    message_id INTEGER,
    platform TEXT,
    url TEXT,
    level TEXT,
    event TEXT,
    fields TEXT
)
"""


class AsyncSessionOverSqlite:
    def __init__(self, session: Session) -> None:
        self._session = session

    async def execute(self, *args: Any) -> Any:
        return self._session.execute(*args)


class SqliteSessions:
    """Stands in for the session factory, runs the SQL in memory."""

    def __init__(self) -> None:
        self._engine = create_engine("sqlite://", poolclass=StaticPool)
        with self._engine.begin() as connection:
            connection.execute(text(_TABLE))

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator[AsyncSessionOverSqlite]:
        with Session(self._engine) as session, session.begin():
            yield AsyncSessionOverSqlite(session)

    @contextlib.asynccontextmanager
    async def __call__(self) -> AsyncIterator[AsyncSessionOverSqlite]:
        with Session(self._engine) as session:
            yield AsyncSessionOverSqlite(session)

    def close(self) -> None:
        self._engine.dispose()


class NoSessions:
    def begin(self) -> None:
        raise AssertionError("the database was called")


@pytest.fixture
def repository() -> Iterator[JobEventRepository]:
    sessions = SqliteSessions()
    yield JobEventRepository(sessions)
    sessions.close()


def _event(second: int, name: str, level: str = "info") -> LogEvent:
    return LogEvent(
        at=datetime(2026, 1, 2, 3, 4, second, tzinfo=UTC),
        level=level,
        event=name,
        fields={},
    )


async def _record(
    repository: JobEventRepository,
    events: list[LogEvent],
    *,
    job_id: str = "job-1",
    platform: str = "instagram",
    url: str = _STORY,
) -> None:
    await repository.record(
        job_id=job_id,
        attempt=2,
        chat_id=-1001,
        message_id=7,
        platform=platform,
        url=url,
        events=events,
    )


def test_recorded_event_is_found_with_everything_known_about_it(
    repository: JobEventRepository,
) -> None:
    event = LogEvent(
        at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        level="warning",
        event="extractor_failed",
        fields={"tool": "yt-dlp", "exit_code": 0, "error": None},
    )

    async def scenario() -> list[dict[str, Any]]:
        await _record(repository, [event])
        found = await repository.find(JobEventFilter(limit=10))

        return [record.model_dump() for record in found]

    assert asyncio.run(scenario()) == [
        {
            # SQLite drops the time zone, Postgres keeps it
            "at": datetime(2026, 1, 2, 3, 4, 5),
            "job_id": "job-1",
            "attempt": 2,
            "chat_id": -1001,
            "message_id": 7,
            "platform": "instagram",
            "url": _STORY,
            "level": "warning",
            "event": "extractor_failed",
            "fields": {"tool": "yt-dlp", "exit_code": 0, "error": None},
        }
    ]


def test_newest_events_are_returned_oldest_first(
    repository: JobEventRepository,
) -> None:
    async def scenario() -> list[str]:
        # The time decides, not the order of writing
        await _record(repository, [_event(3, "third"), _event(1, "first")])
        # Two events of the same moment keep the order of writing
        await _record(repository, [_event(2, "second"), _event(3, "fourth")])

        return [
            record.event
            for record in await repository.find(JobEventFilter(limit=3))
        ]

    assert asyncio.run(scenario()) == ["second", "third", "fourth"]


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"job_id": "job-2"}, ["other started", "other failed"]),
        ({"platform": "instagram"}, ["story started"]),
        ({"event": "other failed"}, ["other failed"]),
        ({"level": "warning"}, ["other failed"]),
        ({"url": "stories/some_user"}, ["story started"]),
        # As LIKE wildcards these two would match
        ({"url": "stories%user"}, []),
        ({"url": "some_user/video"}, []),
        ({"job_id": "job-1", "level": "warning"}, []),
    ],
)
def test_only_events_matching_every_filter_are_found(
    repository: JobEventRepository,
    filters: dict[str, str],
    expected: list[str],
) -> None:
    async def scenario() -> list[str]:
        await _record(repository, [_event(1, "story started")])
        await _record(
            repository,
            [_event(2, "other started"), _event(3, "other failed", "warning")],
            job_id="job-2",
            platform="tiktok",
            url="https://www.tiktok.com/@some-user/video/7412345678901234567",
        )
        found = await repository.find(JobEventFilter(**filters, limit=10))

        return [record.event for record in found]

    assert asyncio.run(scenario()) == expected


def test_attempt_without_events_does_not_touch_the_database() -> None:
    repository = JobEventRepository(NoSessions())

    asyncio.run(_record(repository, []))
