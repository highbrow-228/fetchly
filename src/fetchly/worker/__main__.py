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
from fetchly.cache import FileIdCache
from fetchly.config import Settings
from fetchly.db import (
    ChatRepository,
    DownloadRepository,
    JobEventRepository,
    MediaRepository,
)
from fetchly.db.partitions import MonthlyPartitions
from fetchly.extractors.registry import build_registry
from fetchly.extractors.workspace import Workspace
from fetchly.fallback import (
    HelperLoginService,
    HelperSessionStore,
    add_helper_routes,
    build_helper,
)
from fetchly.materials.registry import build_parsers
from fetchly.queue import JobQueue, MessageTracker
from fetchly.ratelimit import PlatformPauser, SendLimiter
from fetchly.readiness import readiness_checks
from fetchly.redis_client import create_redis
from fetchly.telemetry import Metrics, setup_logging
from fetchly.telemetry.server import add_telemetry_routes, start_site
from fetchly.worker.alerts import LoginAlert
from fetchly.worker.consumer import Consumer
from fetchly.worker.endpoints import add_job_routes
from fetchly.worker.fetcher import MediaFetcher
from fetchly.worker.maintenance import Maintenance
from fetchly.worker.processor import JobProcessor
from fetchly.worker.reporter import Reporter
from fetchly.worker.sender import MediaSender
from fetchly.worker.url_lock import UrlLock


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
        downloads = DownloadRepository(sessions)
        events = JobEventRepository(sessions)
        workspace = Workspace(settings.shared_dir, settings.cookies_dir)

        helper_sessions = HelperSessionStore(
            redis, settings.helper_session.get_secret_value()
        )
        helper = build_helper(settings, redis, workspace, helper_sessions)
        stack.push_async_callback(helper.close)
        helper_login = HelperLoginService(
            helper_sessions,
            api_id=settings.telegram_api_id,
            api_hash=settings.telegram_api_hash.get_secret_value(),
        )
        stack.push_async_callback(helper_login.close)

        queue = JobQueue(
            redis,
            consumer=socket.gethostname(),
            claim_idle_ms=settings.job_claim_idle_seconds * 1000,
            block_ms=settings.queue_block_seconds * 1000,
        )

        processor = JobProcessor(
            cache=FileIdCache(
                redis, MediaRepository(sessions), settings.cache_ttl_seconds
            ),
            url_lock=UrlLock(
                redis,
                ttl_seconds=settings.url_lock_ttl_seconds,
                wait_seconds=settings.url_lock_wait_seconds,
            ),
            fetcher=MediaFetcher(
                pauser=PlatformPauser(
                    redis,
                    settings.pause_base_seconds,
                    settings.pause_max_seconds,
                ),
                registry=build_registry(settings, workspace),
                helper=helper,
                metrics=metrics,
            ),
            parsers=build_parsers(settings),
            workspace=workspace,
            sender=MediaSender(
                bot,
                SendLimiter(
                    redis,
                    settings.send_rate_per_chat_per_minute,
                    settings.send_rate_global_per_second,
                ),
                redis,
                progress_ttl_seconds=settings.job_state_ttl_seconds,
            ),
            metrics=metrics,
            max_bytes=settings.max_file_size_bytes,
        )

        reporter = Reporter(
            bot=bot,
            tracker=MessageTracker(redis, settings.job_state_ttl_seconds),
            chats=ChatRepository(sessions),
            downloads=downloads,
            metrics=metrics,
            login_alert=LoginAlert(bot, redis, settings.owner_id),
        )

        consumer = Consumer(
            queue,
            processor,
            reporter,
            events,
            max_attempts=settings.job_max_attempts,
            heartbeat_seconds=settings.job_heartbeat_seconds,
            idle_seconds=settings.queue_block_seconds,
        )

        maintenance = Maintenance(
            MonthlyPartitions(
                sessions, "downloads", lock_id=settings.partition_lock_id
            ),
            MonthlyPartitions(
                sessions, "job_events", lock_id=settings.partition_lock_id
            ),
            workspace,
            interval_seconds=settings.maintenance_interval_seconds,
            stale_seconds=settings.workdir_stale_seconds,
            downloads_keep_months=settings.downloads_retention_months,
            events_keep_months=settings.job_events_retention_months,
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
        add_helper_routes(
            telemetry,
            helper_login,
            helper,
            admin_token=settings.admin_token.get_secret_value(),
        )
        add_job_routes(
            telemetry,
            events,
            admin_token=settings.admin_token.get_secret_value(),
        )

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()

        for signum in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(signum, stop.set)

        await queue.ensure_group()
        site = await start_site(telemetry, settings.worker_metrics_port)
        stack.push_async_callback(site.cleanup)

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(maintenance.run(stop))

            for _ in range(settings.worker_concurrency):
                tasks.create_task(consumer.run(stop))


def main() -> None:
    settings = Settings()
    setup_logging(settings.log_level)
    asyncio.run(run(settings))


if __name__ == "__main__":
    main()
