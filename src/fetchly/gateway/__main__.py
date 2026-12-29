# Standard library imports
import asyncio
import contextlib
import signal
import socket

# Third-party imports
from aiohttp import web
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Local imports
from fetchly.botapi import create_bot
from fetchly.config import Settings
from fetchly.db import ChatRepository, DownloadRepository
from fetchly.gateway.access import ChatAccess
from fetchly.gateway.app import build_dispatcher, build_webhook_app
from fetchly.gateway.bootstrap import leave_cloud_api, register_webhook
from fetchly.gateway.commands import StatsCommand
from fetchly.gateway.intake import LinkIntake
from fetchly.gateway.membership import MembershipTracker
from fetchly.queue import JobQueue, MessageTracker
from fetchly.ratelimit import IntakeLimiter
from fetchly.readiness import readiness_checks
from fetchly.redis_client import create_redis
from fetchly.telemetry import Metrics, setup_logging
from fetchly.telemetry.server import add_telemetry_routes, start_site


async def run(settings: Settings) -> None:
    # Whatever was opened is closed, in reverse order
    # also when the start fails halfway or one close raises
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
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        bot = create_bot(settings)
        stack.push_async_callback(bot.session.close)
        metrics = Metrics()

        queue = JobQueue(
            redis,
            consumer=socket.gethostname(),
            claim_idle_ms=settings.job_claim_idle_seconds * 1000,
            block_ms=settings.queue_block_seconds * 1000,
        )

        intake = LinkIntake(
            ChatAccess(
                bot,
                redis,
                allowed_chats=settings.allowed_chats,
                trusted_users=settings.trusted_users,
            ),
            queue,
            MessageTracker(redis, settings.job_state_ttl_seconds),
            IntakeLimiter(
                redis,
                settings.user_rate_per_minute,
                settings.chat_rate_per_minute,
            ),
            metrics,
            max_links=settings.max_links_per_message,
        )

        dispatcher = build_dispatcher(
            intake,
            StatsCommand(
                DownloadRepository(
                    sessions, partition_lock_id=settings.partition_lock_id
                ),
                queue,
            ),
            MembershipTracker(ChatRepository(sessions)),
            settings.owner_id,
        )

        async def refresh_metrics() -> None:
            metrics.queue_length.set(await queue.length())
            metrics.dead_length.set(await queue.dead_length())

        telemetry = web.Application()
        add_telemetry_routes(
            telemetry,
            metrics,
            refresh_metrics,
            readiness_checks(redis, engine),
        )

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)

        await queue.ensure_group()
        telemetry_site = await start_site(
            telemetry, settings.gateway_metrics_port
        )
        stack.push_async_callback(telemetry_site.cleanup)
        # Opened last, so closed first
        # the updates in progress still have Redis and the bot
        webhook_site = await start_site(
            build_webhook_app(
                dispatcher,
                bot,
                secret=settings.webhook_secret.get_secret_value(),
                path=settings.webhook_path,
                shutdown_wait_seconds=settings.gateway_shutdown_wait_seconds,
            ),
            settings.gateway_port,
        )
        stack.push_async_callback(webhook_site.cleanup)

        await leave_cloud_api(settings.bot_token.get_secret_value(), redis)

        await register_webhook(
            bot,
            settings.webhook_url,
            settings.webhook_secret.get_secret_value(),
            dispatcher.resolve_used_update_types(),
        )

        await stop.wait()


def main() -> None:
    settings = Settings()
    setup_logging(settings.log_level)
    asyncio.run(run(settings))


if __name__ == "__main__":
    main()
