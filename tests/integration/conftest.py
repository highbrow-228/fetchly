"""Fixtures of the tests that need a real Redis and a real Postgres.

The stores are throwaway ones: the tests flush Redis and truncate tables.
Their ports come from FETCHLY_TEST_REDIS_PORT and FETCHLY_TEST_POSTGRES_PORT,
nothing is read from .env.
"""

# Standard library imports
import asyncio
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

# Third-party imports
import pytest
from redis.asyncio import Redis
from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

# Local imports
from fetchly.config import Settings

_ROOT = Path(__file__).resolve().parents[2]
_HOST = "127.0.0.1"
# The stores of a real stack know neither of these
_PASSWORD = "integration-only"
_DATABASE = "fetchly_test"
_TABLES = "chats, media_cache, link_aliases, downloads, job_events"


def _port(variable: str, taken_by_real_stack: str) -> int:
    value = os.environ.get(variable)
    if not value:
        pytest.fail(f"{variable} is not set, see README")

    default = Settings.model_fields[taken_by_real_stack].default
    if int(value) == default:
        pytest.fail(f"{variable}={value} is the port of a real stack")

    return int(value)


@pytest.fixture(scope="session")
def redis_port() -> int:
    port = _port("FETCHLY_TEST_REDIS_PORT", "redis_port")

    async def must_be_empty() -> None:
        redis = Redis(host=_HOST, port=port, password=_PASSWORD)

        try:
            if await redis.dbsize():
                pytest.fail("the test Redis is not empty, refusing to flush")
        finally:
            await redis.aclose()

    asyncio.run(must_be_empty())

    return port


@pytest.fixture(scope="session")
def postgres_url(tmp_path_factory: pytest.TempPathFactory) -> URL:
    """The address of the test database, migrated to head."""
    port = _port("FETCHLY_TEST_POSTGRES_PORT", "postgres_port")
    url = URL.create(
        "postgresql+asyncpg",
        username=_DATABASE,
        password=_PASSWORD,
        host=_HOST,
        port=port,
        database=_DATABASE,
    )

    async def must_be_empty() -> None:
        engine = create_async_engine(url)

        try:
            async with engine.connect() as connection:
                tables = await connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_tables"
                        " WHERE schemaname = 'public'"
                    )
                )
        finally:
            await engine.dispose()

        if tables:
            pytest.fail("the test database is not empty, refusing to use it")

    asyncio.run(must_be_empty())

    # A directory without .env, so the migration reads the variables alone
    workdir = tmp_path_factory.mktemp("alembic")
    config = workdir / "alembic.ini"
    migrations = _ROOT / "src" / "fetchly" / "db" / "migrations"
    config.write_text(f"[alembic]\nscript_location = {migrations}\n")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(config),
            "upgrade",
            "head",
        ],
        cwd=workdir,
        check=True,
        env={
            **os.environ,
            "POSTGRES_HOST": _HOST,
            "POSTGRES_PORT": str(port),
            "POSTGRES_USER": _DATABASE,
            "POSTGRES_PASSWORD": _PASSWORD,
            "POSTGRES_DB": _DATABASE,
            "REDIS_PASSWORD": _PASSWORD,
            "BOT_TOKEN": "123456:token",
            "TELEGRAM_API_ID": "12345",
            "TELEGRAM_API_HASH": "api-hash",
            "WEBHOOK_SECRET": "webhook-secret",
            "OWNER_ID": "1001",
        },
    )

    return url


@pytest.fixture
def make_redis(redis_port: int) -> Callable[[], Redis]:
    """Makes clients of an emptied Redis; the test closes what it makes."""

    def make() -> Redis:
        return Redis(
            host=_HOST,
            port=redis_port,
            password=_PASSWORD,
            decode_responses=True,
        )

    async def flush() -> None:
        redis = make()

        try:
            await redis.flushdb()
        finally:
            await redis.aclose()

    asyncio.run(flush())

    return make


@pytest.fixture
def make_engine(postgres_url: URL) -> Callable[[], AsyncEngine]:
    """Makes engines of a database with empty tables; the test disposes of
    what it makes.
    """

    def make() -> AsyncEngine:
        return create_async_engine(postgres_url)

    async def truncate() -> None:
        engine = make()

        try:
            async with engine.begin() as connection:
                await connection.execute(text(f"TRUNCATE {_TABLES}"))
        finally:
            await engine.dispose()

    asyncio.run(truncate())

    return make
