# Standard library imports

# Third-party imports
from sqlalchemy import insert, select

# Local imports
from fetchly.db.engine import SessionFactory
from fetchly.db.models import JobEventFilter, JobEventRecord
from fetchly.db.tables import JobEvent
from fetchly.domain.models import LogEvent


class JobEventRepository:
    """The log events of every attempt of every job, to see afterwards what
    happened to a link.
    """

    def __init__(self, sessions: SessionFactory) -> None:
        self._sessions = sessions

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

    async def find(self, wanted: JobEventFilter) -> list[JobEventRecord]:
        """The newest `wanted.limit` events that match every given filter,
        oldest first.
        """
        statement = select(JobEvent)
        if wanted.job_id is not None:
            statement = statement.where(JobEvent.job_id == wanted.job_id)

        if wanted.url is not None:
            statement = statement.where(
                JobEvent.url.contains(wanted.url, autoescape=True)
            )

        if wanted.platform is not None:
            statement = statement.where(JobEvent.platform == wanted.platform)

        if wanted.event is not None:
            statement = statement.where(JobEvent.event == wanted.event)

        if wanted.level is not None:
            statement = statement.where(JobEvent.level == wanted.level)

        statement = statement.order_by(
            JobEvent.created_at.desc(), JobEvent.id.desc()
        ).limit(wanted.limit)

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
