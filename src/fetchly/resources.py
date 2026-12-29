# Standard library imports
import asyncio
import contextlib
import signal
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass

# Third-party imports
from aiogram import Bot
from aiohttp import web
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Local imports
from fetchly.botapi import create_bot
from fetchly.config import Settings
from fetchly.db import SessionFactory
from fetchly.queue import JobQueue
from fetchly.readiness import readiness_checks
from fetchly.redis_client import create_redis
from fetchly.telemetry import Metrics
from fetchly.telemetry.server import ReadinessCheck, add_telemetry_routes


@dataclass(frozen=True)
class Resources:
    """What the gateway and the worker both run on."""

    redis: Redis
    sessions: SessionFactory
    bot: Bot
    queue: JobQueue
    metrics: Metrics
    # Has /healthz, /readyz and /metrics, a service adds its own routes
    # and starts it
    telemetry: web.Application
    # What /readyz asks, by the name of the part
    # a service adds what only it can tell
    checks: dict[str, ReadinessCheck]
    # Set by SIGTERM and SIGINT
    stop: asyncio.Event


@contextlib.asynccontextmanager
async def open_resources(settings: Settings) -> AsyncIterator[Resources]:
    """Open the connections of a service and close them on the way out.

    Whatever was opened is closed, in reverse order, also when the start
    fails halfway or one close raises.
    """
    async with contextlib.AsyncExitStack() as stack:
        redis = create_redis(settings)
        stack.push_async_callback(redis.aclose)
        engine = create_async_engine(
            settings.postgres_url,
            pool_pre_ping=True,
            # A failed statement would print its values, links among them
            hide_parameters=True,
        )
        stack.push_async_callback(engine.dispose)
        bot = create_bot(settings)
        stack.push_async_callback(bot.session.close)
        metrics = Metrics()

        queue = JobQueue(
            redis,
            consumer=socket.gethostname(),
            claim_idle_ms=settings.job_claim_idle_seconds * 1000,
            block_ms=settings.queue_block_seconds * 1000,
        )

        async def refresh_metrics() -> None:
            metrics.queue_length.set(await queue.length())
            metrics.dead_length.set(await queue.dead_length())

        checks = readiness_checks(redis, engine)
        telemetry = web.Application()
        add_telemetry_routes(telemetry, metrics, refresh_metrics, checks)

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)

        await queue.ensure_group()

        yield Resources(
            redis=redis,
            sessions=async_sessionmaker(engine, expire_on_commit=False),
            bot=bot,
            queue=queue,
            metrics=metrics,
            telemetry=telemetry,
            checks=checks,
            stop=stop,
        )
