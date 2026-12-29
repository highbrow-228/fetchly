# Standard library imports
from datetime import UTC, date, datetime, timedelta

# Third-party imports
from sqlalchemy import Integer, cast, func, insert, select, text

# Local imports
from fetchly.db.engine import SessionFactory
from fetchly.db.models import PlatformStats
from fetchly.db.tables import Download
from fetchly.extractors.enums import Result


class DownloadRepository:
    def __init__(
        self, sessions: SessionFactory, *, partition_lock_id: int
    ) -> None:
        self._sessions = sessions
        self._partition_lock_id = partition_lock_id

    async def record(
        self,
        *,
        chat_id: int,
        platform: str,
        result: Result,
        duration_ms: int,
        size_bytes: int,
        from_cache: bool,
    ) -> None:
        statement = insert(Download).values(
            chat_id=chat_id,
            platform=platform,
            result=result.value,
            duration_ms=duration_ms,
            size_bytes=size_bytes,
            from_cache=from_cache,
        )

        async with self._sessions.begin() as session:
            await session.execute(statement)

    async def stats_since(self, since: datetime) -> list[PlatformStats]:
        succeeded = func.sum(cast(Download.result == Result.OK.value, Integer))
        cached = func.sum(cast(Download.from_cache, Integer))

        statement = (
            select(Download.platform, func.count(), succeeded, cached)
            .where(Download.created_at >= since)
            .group_by(Download.platform)
            .order_by(Download.platform)
        )

        async with self._sessions() as session:
            rows = (await session.execute(statement)).all()

        return [
            PlatformStats(
                platform=row[0],
                total=row[1],
                succeeded=row[2] or 0,
                from_cache=row[3] or 0,
            )
            for row in rows
        ]

    async def ensure_partitions(self) -> None:
        """Create partitions for the current and the next month if missing."""
        this_month = datetime.now(UTC).date().replace(day=1)

        async with self._sessions.begin() as session:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:id)"),
                {"id": self._partition_lock_id},
            )

            for start in (this_month, _next_month(this_month)):
                await session.execute(text(partition_ddl(start)))


def partition_ddl(start: date) -> str:
    end = _next_month(start)

    return (
        f"CREATE TABLE IF NOT EXISTS downloads_{start:%Y_%m} PARTITION OF"
        f" downloads FOR VALUES FROM ('{start.isoformat()}') TO"
        f" ('{end.isoformat()}')"
    )


def _next_month(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)
