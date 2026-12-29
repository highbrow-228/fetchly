# Standard library imports
import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import datetime, tzinfo
from typing import Any, Optional

# Third-party imports
import pytest
from structlog.testing import capture_logs

# Local imports
from fetchly.db import DownloadRepository, JobEventRepository
from fetchly.worker.maintenance import Maintenance


class December(datetime):
    @classmethod
    def now(cls, tz: Optional[tzinfo] = None) -> "December":
        return cls(2026, 12, 31, 23, 0, tzinfo=tz)


class RecordingSessions:
    """Stands in for the session factory; keeps the DDL it was given."""

    def __init__(self) -> None:
        self.ddl: list[str] = []

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator["RecordingSessions"]:
        yield self

    async def execute(self, statement: Any, *_: Any) -> None:
        if str(statement).startswith("CREATE"):
            self.ddl.append(str(statement))


class StoppingWorkspace:
    """The last step of a round; stops the loop after the first one."""

    def __init__(self, stop: asyncio.Event) -> None:
        self._stop = stop
        self.purged: list[int] = []

    async def purge_stale(self, max_age_seconds: int) -> None:
        self.purged.append(max_age_seconds)
        self._stop.set()


def test_partitions_of_both_tables_are_created_over_the_new_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("fetchly.db.partitions.datetime", December)
    sessions = RecordingSessions()

    async def one_round() -> None:
        stop = asyncio.Event()
        maintenance = Maintenance(
            DownloadRepository(sessions, partition_lock_id=1),
            JobEventRepository(sessions, partition_lock_id=1),
            StoppingWorkspace(stop),
            interval_seconds=3600,
            stale_seconds=900,
        )
        async with asyncio.timeout(5):
            await maintenance.run(stop)

    asyncio.run(one_round())

    assert sorted(sessions.ddl) == [
        "CREATE TABLE IF NOT EXISTS downloads_2026_12 PARTITION OF downloads"
        " FOR VALUES FROM ('2026-12-01') TO ('2027-01-01')",
        "CREATE TABLE IF NOT EXISTS downloads_2027_01 PARTITION OF downloads"
        " FOR VALUES FROM ('2027-01-01') TO ('2027-02-01')",
        "CREATE TABLE IF NOT EXISTS job_events_2026_12 PARTITION OF job_events"
        " FOR VALUES FROM ('2026-12-01') TO ('2027-01-01')",
        "CREATE TABLE IF NOT EXISTS job_events_2027_01 PARTITION OF job_events"
        " FOR VALUES FROM ('2027-01-01') TO ('2027-02-01')",
    ]


class BrokenSessions:
    def begin(self) -> None:
        raise ConnectionError("Postgres is down")


@pytest.mark.parametrize(
    ("broken", "created", "step"),
    [
        (
            "downloads",
            ["job_events_2026_12", "job_events_2027_01"],
            "download_partitions",
        ),
        (
            "job_events",
            ["downloads_2026_12", "downloads_2027_01"],
            "event_partitions",
        ),
    ],
)
def test_failed_step_is_logged_and_the_others_still_run(
    monkeypatch: pytest.MonkeyPatch,
    broken: str,
    created: list[str],
    step: str,
) -> None:
    monkeypatch.setattr("fetchly.db.partitions.datetime", December)
    working = RecordingSessions()
    sessions = {"downloads": working, "job_events": working}
    sessions[broken] = BrokenSessions()

    async def one_round() -> list[int]:
        stop = asyncio.Event()
        workspace = StoppingWorkspace(stop)
        maintenance = Maintenance(
            DownloadRepository(sessions["downloads"], partition_lock_id=1),
            JobEventRepository(sessions["job_events"], partition_lock_id=1),
            workspace,
            interval_seconds=3600,
            stale_seconds=900,
        )
        async with asyncio.timeout(5):
            await maintenance.run(stop)

        return workspace.purged

    with capture_logs() as logs:
        purged = asyncio.run(one_round())

    # CREATE TABLE IF NOT EXISTS <name> ...
    assert [ddl.split()[5] for ddl in working.ddl] == created
    assert purged == [900]
    assert [(entry["event"], entry["step"]) for entry in logs] == [
        ("maintenance_failed", step)
    ]
