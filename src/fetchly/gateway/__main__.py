# Standard library imports
import asyncio
import contextlib

# Local imports
from fetchly.config import Settings
from fetchly.db import ChatRepository, DownloadRepository
from fetchly.gateway.access import ChatAccess
from fetchly.gateway.app import build_dispatcher, build_webhook_app
from fetchly.gateway.bootstrap import leave_cloud_api, register_webhook
from fetchly.gateway.commands import StatsCommand
from fetchly.gateway.errors import WebhookNotRegisteredError
from fetchly.gateway.intake import LinkIntake
from fetchly.gateway.membership import MembershipTracker
from fetchly.queue import MessageTracker
from fetchly.ratelimit import IntakeLimiter
from fetchly.resources import open_resources
from fetchly.telemetry import setup_logging
from fetchly.telemetry.server import start_site


async def run(settings: Settings) -> None:
    async with contextlib.AsyncExitStack() as stack:
        shared = await stack.enter_async_context(open_resources(settings))
        redis, bot, queue = shared.redis, shared.bot, shared.queue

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
            shared.metrics,
            max_links=settings.max_links_per_message,
        )

        dispatcher = build_dispatcher(
            intake,
            StatsCommand(DownloadRepository(shared.sessions), queue),
            MembershipTracker(ChatRepository(shared.sessions)),
            settings.owner_id,
        )

        registered = asyncio.Event()

        async def webhook() -> None:
            if not registered.is_set():
                raise WebhookNotRegisteredError

        # Until Telegram knows the address no update comes
        # a deploy must not call such a gateway ready
        shared.checks["webhook"] = webhook

        telemetry_site = await start_site(
            shared.telemetry, settings.gateway_metrics_port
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
        registered.set()

        await shared.stop.wait()


def main() -> None:
    settings = Settings()
    setup_logging(settings.log_level)
    asyncio.run(run(settings))


if __name__ == "__main__":
    main()
