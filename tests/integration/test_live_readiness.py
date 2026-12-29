# Standard library imports
import asyncio
from collections.abc import Callable

# Third-party imports
import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncEngine

# Local imports
from fetchly.readiness import readiness_checks

pytestmark = pytest.mark.integration


def test_both_checks_pass_against_living_stores(
    make_redis: Callable[[], Redis], make_engine: Callable[[], AsyncEngine]
) -> None:
    async def scenario() -> list[str]:
        redis, engine = make_redis(), make_engine()

        try:
            checks = readiness_checks(redis, engine)

            for check in checks.values():
                await check()

            return list(checks)
        finally:
            await redis.aclose()
            await engine.dispose()

    assert asyncio.run(scenario()) == ["redis", "postgres"]


def test_redis_check_fails_when_redis_refuses_the_client(
    make_redis: Callable[[], Redis], make_engine: Callable[[], AsyncEngine]
) -> None:
    async def scenario() -> None:
        living, engine = make_redis(), make_engine()
        port = living.connection_pool.connection_kwargs["port"]
        stranger = Redis(host="127.0.0.1", port=port, password="wrong")

        try:
            await readiness_checks(stranger, engine)["redis"]()
        finally:
            await living.aclose()
            await stranger.aclose()
            await engine.dispose()

    with pytest.raises(RedisError):
        asyncio.run(scenario())
