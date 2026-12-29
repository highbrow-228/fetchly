# Standard library imports
import asyncio
import socket
from urllib.parse import urlsplit

# Third-party imports
import structlog
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from redis.asyncio import Redis

log = structlog.stdlib.get_logger(__name__)

# Redis key that says the bot has logged out of the cloud Bot API
_LOGOUT_MARKER = "fetchly:cloud-logout-done"

# The cloud could not be reached, failed itself or asked to wait
# none of them means the bot is logged out
_NOT_ANSWERED = (TelegramNetworkError, TelegramServerError, TelegramRetryAfter)


async def leave_cloud_api(token: str, redis: Redis) -> None:
    """Call logOut on the cloud Bot API once; later starts skip it."""
    if not await redis.set(_LOGOUT_MARKER, "1", nx=True):
        return

    cloud = Bot(token)

    try:
        await cloud.log_out()
        log.info("cloud_api_logged_out")
    except _NOT_ANSWERED:
        # Telegram did not say yes or no, the next start tries again
        await redis.delete(_LOGOUT_MARKER)
        raise
    except TelegramAPIError as error:
        # The cloud refuses a bot that is already logged out
        # nothing left to do
        log.info("cloud_api_logout_skipped", error=type(error).__name__)
    finally:
        await cloud.session.close()


async def register_webhook(
    bot: Bot, url: str, secret: str, updates: list[str]
) -> None:
    # The Bot API server remembers the address behind the host name
    # Docker may give the container a new one on restart
    # An explicit address replaces the old one
    host = urlsplit(url).hostname or ""
    address = await asyncio.to_thread(socket.gethostbyname, host)

    await bot.set_webhook(
        url, secret_token=secret, allowed_updates=updates, ip_address=address
    )
    log.info("webhook_registered")
