# Standard library imports
from typing import Optional

# Third-party imports
from sqlalchemy import insert, select

# Local imports
from fetchly.db.engine import SessionFactory
from fetchly.db.models import JobEventRecord
from fetchly.db.partitions import (
    drop_month_partitions,
    ensure_month_partitions,
)
from fetchly.db.tables import JobEvent
from fetchly.telemetry.models import LogEvent


class JobEventRepository:
    """The log events of every attempt of every job, to see afterwards what
    happened to a link.
    """

    def __init__(
        self, sessions: SessionFactory, *, partition_lock_id: int
    ) -> None:
        self._sessions = sessions
        self._partition_lock_id = partition_lock_id

    async def record(
        self,
        *,
        job_id: str,
        attempt: int,
        chat_id: int,
        message_id: int,
        platform: str,
        url: str,
        events: list[LogEvent],
    ) -> None:
        """Save the events of one attempt, all or none."""
        if not events:
            return

        rows = [
            {
                "created_at": event.at,
                "job_id": job_id,
                "attempt": attempt,
                "chat_id": chat_id,
                "message_id": message_id,
                "platform": platform,
                "url": url,
                "level": event.level,
                "event": event.event,
                "fields": event.fields,
            }
            for event in events
        ]

        async with self._sessions.begin() as session:
            await session.execute(insert(JobEvent), rows)

    async def find(
        self,
        *,
        job_id: Optional[str] = None,
        url: Optional[str] = None,
        platform: Optional[str] = None,
        event: Optional[str] = None,
        level: Optional[str] = None,
        limit: int,
    ) -> list[JobEventRecord]:
        """The newest `limit` events that match every given filter, oldest
        first. `url` matches any link that contains it.
        """
        statement = select(JobEvent)
        if job_id is not None:
            statement = statement.where(JobEvent.job_id == job_id)

        if url is not None:
            statement = statement.where(
                JobEvent.url.contains(url, autoescape=True)
            )

        if platform is not None:
            statement = statement.where(JobEvent.platform == platform)

        if event is not None:
            statement = statement.where(JobEvent.event == event)

        if level is not None:
            statement = statement.where(JobEvent.level == level)

        statement = statement.order_by(
            JobEvent.created_at.desc(), JobEvent.id.desc()
        ).limit(limit)

        async with self._sessions() as session:
            rows = (await session.execute(statement)).scalars().all()

        return [
            JobEventRecord(
                at=row.created_at,
                job_id=row.job_id,
                attempt=row.attempt,
                chat_id=row.chat_id,
                message_id=row.message_id,
                platform=row.platform,
                url=row.url,
                level=row.level,
                event=row.event,
                fields=row.fields,
            )
            for row in reversed(rows)
        ]

    async def ensure_partitions(self) -> None:
        """Create partitions for the current and the next month if missing."""
        await ensure_month_partitions(
            self._sessions, "job_events", lock_id=self._partition_lock_id
        )

    async def drop_old_partitions(self, keep_months: int) -> list[str]:
        """Delete the rows of the months before the current one and the
        `keep_months` before it. Returns the partitions dropped.
        """
        return await drop_month_partitions(
            self._sessions,
            "job_events",
            keep_months=keep_months,
            lock_id=self._partition_lock_id,
        )
