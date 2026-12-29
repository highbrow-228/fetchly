# Standard library imports
from datetime import datetime

# Third-party imports
from sqlalchemy import Integer, cast, func, insert, select

# Local imports
from fetchly.db.engine import SessionFactory
from fetchly.db.models import PlatformStats
from fetchly.db.partitions import (
    drop_month_partitions,
    ensure_month_partitions,
)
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
        job_id: str,
        chat_id: int,
        platform: str,
        result: Result,
        duration_ms: int,
        size_bytes: int,
        from_cache: bool,
    ) -> None:
        statement = insert(Download).values(
            job_id=job_id,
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
        await ensure_month_partitions(
            self._sessions, "downloads", lock_id=self._partition_lock_id
        )

    async def drop_old_partitions(self, keep_months: int) -> list[str]:
        """Delete the rows of the months before the current one and the
        `keep_months` before it. Returns the partitions dropped.
        """
        return await drop_month_partitions(
            self._sessions,
            "downloads",
            keep_months=keep_months,
            lock_id=self._partition_lock_id,
        )
