# Standard library imports
import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

# Third-party imports
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

# Local imports
from fetchly.db import DownloadRepository, JobEventRepository
from fetchly.db.tables import Base
from fetchly.extractors.enums import Result
from fetchly.telemetry.models import LogEvent

pytestmark = pytest.mark.integration


def _partitions(table: str) -> str:
    return (
        "SELECT child.relname FROM pg_inherits"
        " JOIN pg_class parent ON parent.oid = inhparent"
        " JOIN pg_class child ON child.oid = inhrelid"
        f" WHERE parent.relname = '{table}' ORDER BY 1"
    )


def test_migrated_database_matches_the_tables_in_code(
    make_engine: Callable[[], AsyncEngine],
) -> None:
    def differences(connection: Connection) -> list[object]:
        context = MigrationContext.configure(
            connection,
            # Partitions are tables of their own to Postgres, not to the code
            opts={
                "include_object": lambda item, name, kind, *_: not (
                    kind == "table" and name not in Base.metadata.tables
                )
            },
        )

        return list(compare_metadata(context, Base.metadata))

    async def scenario() -> list[object]:
        engine = make_engine()

        try:
            async with engine.connect() as connection:
                return await connection.run_sync(differences)
        finally:
            await engine.dispose()

    assert asyncio.run(scenario()) == []


def test_partitions_of_this_and_the_next_month_are_created_once(
    make_engine: Callable[[], AsyncEngine],
) -> None:
    this_month = datetime.now(UTC).date().replace(day=1)
    next_month = (this_month + timedelta(days=32)).replace(day=1)

    async def scenario() -> list[str]:
        engine = make_engine()
        downloads = DownloadRepository(
            async_sessionmaker(engine), partition_lock_id=1
        )

        try:
            await downloads.ensure_partitions()
            # A second worker does the same right after
            await downloads.ensure_partitions()

            async with engine.connect() as connection:
                rows = await connection.execute(text(_partitions("downloads")))

                return [row[0] for row in rows]
        finally:
            await engine.dispose()

    names = asyncio.run(scenario())

    assert f"downloads_{this_month:%Y_%m}" in names
    assert f"downloads_{next_month:%Y_%m}" in names


def test_download_is_stored_in_the_partition_of_its_month_and_counted(
    make_engine: Callable[[], AsyncEngine],
) -> None:
    month = datetime.now(UTC).date().replace(day=1)

    async def scenario() -> tuple[int, list[tuple[str, int, int, int]]]:
        engine = make_engine()
        downloads = DownloadRepository(
            async_sessionmaker(engine), partition_lock_id=1
        )

        try:
            await downloads.ensure_partitions()

            for result, cached in ((Result.OK, True), (Result.FAILED, False)):
                await downloads.record(
                    job_id="job-1",
                    chat_id=-1001,
                    platform="tiktok",
                    result=result,
                    duration_ms=1200,
                    size_bytes=2048,
                    from_cache=cached,
                )

            async with engine.connect() as connection:
                in_partition = await connection.scalar(
                    text(f"SELECT count(*) FROM downloads_{month:%Y_%m}")
                )

            stats = await downloads.stats_since(
                datetime.now(UTC) - timedelta(hours=1)
            )

            return int(in_partition or 0), [
                (row.platform, row.total, row.succeeded, row.from_cache)
                for row in stats
            ]
        finally:
            await engine.dispose()

    assert asyncio.run(scenario()) == (2, [("tiktok", 2, 1, 1)])


def test_job_events_are_found_by_a_part_of_the_link(
    make_engine: Callable[[], AsyncEngine],
) -> None:
    link = "https://www.tiktok.com/@user/video/7412345678901234567"

    async def scenario() -> list[tuple[str, str, dict[str, object]]]:
        engine = make_engine()
        events = JobEventRepository(
            async_sessionmaker(engine), partition_lock_id=1
        )

        try:
            await events.ensure_partitions()
            await events.record(
                job_id="job-1",
                attempt=1,
                chat_id=-1001,
                message_id=7,
                platform="tiktok",
                url=link,
                events=[
                    LogEvent(
                        at=datetime.now(UTC),
                        level="warning",
                        event="extractor_failed",
                        fields={"tool": "yt-dlp", "exit_code": 1},
                    )
                ],
            )
            await events.record(
                job_id="job-2",
                attempt=1,
                chat_id=-1001,
                message_id=8,
                platform="instagram",
                url="https://www.instagram.com/p/Cxyz123/",
                events=[
                    LogEvent(
                        at=datetime.now(UTC),
                        level="info",
                        event="media_sent",
                        fields={},
                    )
                ],
            )

            found = await events.find(url="7412345678901234567", limit=10)

            return [(row.job_id, row.event, row.fields) for row in found]
        finally:
            await engine.dispose()

    assert asyncio.run(scenario()) == [
        ("job-1", "extractor_failed", {"tool": "yt-dlp", "exit_code": 1})
    ]
