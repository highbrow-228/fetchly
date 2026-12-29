# Standard library imports
import re
from datetime import UTC, date, datetime, timedelta
from typing import Optional

# Third-party imports
from sqlalchemy import text

# Local imports
from fetchly.db.engine import SessionFactory


class MonthlyPartitions:
    """The monthly partitions of one table that is range-partitioned by
    created_at.
    """

    def __init__(
        self, sessions: SessionFactory, table: str, *, lock_id: int
    ) -> None:
        self._sessions = sessions
        self._table = table
        # Serializes the DDL across workers
        self._lock_id = lock_id

    async def ensure(self) -> None:
        """Create the partitions for the current and the next month if they
        are missing.
        """
        this_month = datetime.now(UTC).date().replace(day=1)

        async with self._sessions.begin() as session:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:id)"),
                {"id": self._lock_id},
            )

            for start in (this_month, _next_month(this_month)):
                await session.execute(text(partition_ddl(self._table, start)))

    async def drop_old(self, keep_months: int) -> list[str]:
        """Drop the partitions older than the current month and the
        `keep_months` before it, with their rows. Returns their names.

        The default partition and anything not named like a month stay.
        """
        oldest_kept = datetime.now(UTC).date().replace(day=1)
        for _ in range(keep_months):
            oldest_kept = (oldest_kept - timedelta(days=1)).replace(day=1)

        async with self._sessions.begin() as session:
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:id)"),
                {"id": self._lock_id},
            )
            children = await session.execute(
                text(
                    "SELECT child.relname FROM pg_inherits"
                    " JOIN pg_class parent ON parent.oid = inhparent"
                    " JOIN pg_class child ON child.oid = inhrelid"
                    " WHERE parent.relname = :table ORDER BY 1"
                ),
                {"table": self._table},
            )
            expired = [
                name
                for (name,) in children
                if (month := _month_of(self._table, name))
                and month < oldest_kept
            ]

            for name in expired:
                # The name passed _month_of, so it is the table and digits
                await session.execute(text(f"DROP TABLE {name}"))

        return expired


def partition_ddl(table: str, start: date) -> str:
    end = _next_month(start)

    return (
        f"CREATE TABLE IF NOT EXISTS {table}_{start:%Y_%m} PARTITION OF"
        f" {table} FOR VALUES FROM ('{start.isoformat()}') TO"
        f" ('{end.isoformat()}')"
    )


def _month_of(table: str, partition: str) -> Optional[date]:
    """First day of the month a partition named `<table>_YYYY_MM` holds."""
    found = re.fullmatch(rf"{re.escape(table)}_(\d{{4}})_(\d{{2}})", partition)
    if found is None or not 1 <= int(found[2]) <= 12:
        return None

    return date(int(found[1]), int(found[2]), 1)


def _next_month(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)
