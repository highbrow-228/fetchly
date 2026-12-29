# Standard library imports
import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import datetime, tzinfo
from typing import Any, Optional

# Third-party imports
import pytest
from pydantic import ValidationError
from structlog.testing import capture_logs

# Local imports
from fetchly.config import Settings
from fetchly.db.partitions import MonthlyPartitions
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
            MonthlyPartitions(sessions, "downloads", lock_id=1),
            MonthlyPartitions(sessions, "job_events", lock_id=1),
            StoppingWorkspace(stop),
            interval_seconds=3600,
            stale_seconds=900,
            downloads_keep_months=0,
            events_keep_months=0,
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
            MonthlyPartitions(sessions["downloads"], "downloads", lock_id=1),
            MonthlyPartitions(sessions["job_events"], "job_events", lock_id=1),
            workspace,
            interval_seconds=3600,
            stale_seconds=900,
            downloads_keep_months=0,
            events_keep_months=0,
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


class January(datetime):
    @classmethod
    def now(cls, tz: Optional[tzinfo] = None) -> "January":
        return cls(2027, 1, 15, 12, 0, tzinfo=tz)


class PartitionedSessions:
    """Lists the given partitions; keeps the names it was told to drop."""

    def __init__(
        self,
        partitions: dict[str, list[str]],
        undroppable: Optional[str] = None,
    ) -> None:
        self._partitions = partitions
        self._undroppable = undroppable
        self.listed: list[str] = []
        self.dropped: list[str] = []

    @contextlib.asynccontextmanager
    async def begin(self) -> AsyncIterator["PartitionedSessions"]:
        yield self

    async def execute(
        self, statement: Any, params: Optional[dict[str, Any]] = None
    ) -> list[tuple[str]]:
        sql = str(statement)
        if "pg_inherits" in sql and params is not None:
            self.listed.append(params["table"])
            return [(name,) for name in self._partitions[params["table"]]]

        if sql.startswith("DROP"):
            name = sql.rsplit(maxsplit=1)[-1]
            if name == self._undroppable:
                raise ConnectionError("Postgres is down")

            self.dropped.append(name)

        return []


def _run_one_round(
    sessions: PartitionedSessions, *, downloads: int, events: int
) -> None:
    async def one_round() -> None:
        stop = asyncio.Event()
        maintenance = Maintenance(
            MonthlyPartitions(sessions, "downloads", lock_id=1),
            MonthlyPartitions(sessions, "job_events", lock_id=1),
            StoppingWorkspace(stop),
            interval_seconds=3600,
            stale_seconds=900,
            downloads_keep_months=downloads,
            events_keep_months=events,
        )
        async with asyncio.timeout(5):
            await maintenance.run(stop)

    asyncio.run(one_round())


@pytest.mark.parametrize(
    ("clock", "dropped"),
    [
        (
            December,
            [
                "downloads_2025_11",
                "job_events_2026_09",
                "job_events_2026_10",
            ],
        ),
        # The month before January is in the previous year
        (
            January,
            [
                "downloads_2025_11",
                "downloads_2025_12",
                "job_events_2026_09",
                "job_events_2026_10",
                "job_events_2026_11",
            ],
        ),
    ],
)
def test_months_older_than_the_kept_ones_are_dropped_and_logged(
    monkeypatch: pytest.MonkeyPatch,
    clock: type[datetime],
    dropped: list[str],
) -> None:
    monkeypatch.setattr("fetchly.db.partitions.datetime", clock)
    sessions = PartitionedSessions(
        {
            "downloads": [
                "downloads_2025_11",
                "downloads_2025_12",
                "downloads_2026_01",
                "downloads_2026_12",
                "downloads_default",
            ],
            "job_events": [
                "job_events_2026_09",
                "job_events_2026_10",
                "job_events_2026_11",
                "job_events_2026_12",
                "job_events_2027_01",
                "job_events_default",
            ],
        }
    )

    with capture_logs() as logs:
        _run_one_round(sessions, downloads=12, events=1)

    assert sorted(sessions.dropped) == dropped
    assert {entry["event"] for entry in logs} == {"partitions_dropped"}
    assert sorted(name for e in logs for name in e["partitions"]) == dropped


def test_partitions_not_named_after_a_month_are_never_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("fetchly.db.partitions.datetime", December)
    sessions = PartitionedSessions(
        {
            "downloads": ["downloads_default", "downloads_2020_1"],
            "job_events": [
                "job_events_default",
                "job_events_2020_00",
                "job_events_2020_13",
                "job_events_2020_01_old",
                "job_events_archive_2020_01",
                "old_job_events_2020_01",
            ],
        }
    )

    with capture_logs() as logs:
        _run_one_round(sessions, downloads=1, events=1)

    assert sorted(sessions.listed) == ["downloads", "job_events"]
    assert sessions.dropped == []
    assert logs == []


@pytest.mark.parametrize(
    ("downloads", "events", "listed", "dropped"),
    [
        (0, 1, ["job_events"], ["job_events_2020_01"]),
        (1, 0, ["downloads"], ["downloads_2020_01"]),
    ],
)
def test_zero_months_keeps_every_partition_of_that_table(
    monkeypatch: pytest.MonkeyPatch,
    downloads: int,
    events: int,
    listed: list[str],
    dropped: list[str],
) -> None:
    monkeypatch.setattr("fetchly.db.partitions.datetime", December)
    sessions = PartitionedSessions(
        {
            "downloads": ["downloads_2020_01"],
            "job_events": ["job_events_2020_01"],
        }
    )

    _run_one_round(sessions, downloads=downloads, events=events)

    assert sessions.listed == listed
    assert sessions.dropped == dropped


@pytest.mark.parametrize(
    ("undroppable", "dropped", "step"),
    [
        ("downloads_2020_01", ["job_events_2020_01"], "download_retention"),
        ("job_events_2020_01", ["downloads_2020_01"], "event_retention"),
    ],
)
def test_failed_drop_is_logged_and_the_other_table_is_still_cleaned(
    monkeypatch: pytest.MonkeyPatch,
    undroppable: str,
    dropped: list[str],
    step: str,
) -> None:
    monkeypatch.setattr("fetchly.db.partitions.datetime", December)
    sessions = PartitionedSessions(
        {
            "downloads": ["downloads_2020_01"],
            "job_events": ["job_events_2020_01"],
        },
        undroppable=undroppable,
    )

    with capture_logs() as logs:
        _run_one_round(sessions, downloads=1, events=1)

    assert sessions.dropped == dropped
    assert [
        entry["step"]
        for entry in logs
        if entry["event"] == "maintenance_failed"
    ] == [step]


@pytest.mark.parametrize(
    "name", ["job_events_retention_months", "downloads_retention_months"]
)
def test_negative_retention_is_refused(name: str) -> None:
    given: dict[str, Any] = {
        "bot_token": "123456:token",
        "telegram_api_id": 12345,
        "telegram_api_hash": "api-hash",
        "webhook_secret": "webhook-secret",
        "owner_id": 1001,
        "postgres_password": "postgres-password",
        "redis_password": "redis-password",
        name: -1,
    }

    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None, **given)

    assert [error["loc"] for error in refused.value.errors()] == [(name,)]
