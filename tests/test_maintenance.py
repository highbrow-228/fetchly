# Standard library imports
import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import datetime, tzinfo
from typing import Any, Optional

# Third-party imports
import pytest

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

    async def purge_stale(self, max_age_seconds: int) -> None:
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
