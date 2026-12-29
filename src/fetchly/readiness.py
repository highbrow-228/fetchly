# Third-party imports
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

# Local imports
from fetchly.telemetry.server import ReadinessCheck


def readiness_checks(
    redis: Redis, engine: AsyncEngine
) -> dict[str, ReadinessCheck]:
    """What /readyz of both services asks: one cheap request to each store."""

    async def postgres() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    return {"redis": redis.ping, "postgres": postgres}
