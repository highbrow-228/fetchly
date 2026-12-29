# Standard library imports
from datetime import UTC, date, datetime, timedelta

# Third-party imports
from sqlalchemy import text

# Local imports
from fetchly.db.engine import SessionFactory


async def ensure_month_partitions(
    sessions: SessionFactory, table: str, *, lock_id: int
) -> None:
    """Create the partitions of `table` for the current and the next month
    if they are missing.
    """
    this_month = datetime.now(UTC).date().replace(day=1)

    async with sessions.begin() as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:id)"), {"id": lock_id}
        )

        for start in (this_month, _next_month(this_month)):
            await session.execute(text(partition_ddl(table, start)))


def partition_ddl(table: str, start: date) -> str:
    end = _next_month(start)

    return (
        f"CREATE TABLE IF NOT EXISTS {table}_{start:%Y_%m} PARTITION OF"
        f" {table} FOR VALUES FROM ('{start.isoformat()}') TO"
        f" ('{end.isoformat()}')"
    )


def _next_month(day: date) -> date:
    return (day.replace(day=28) + timedelta(days=4)).replace(day=1)
