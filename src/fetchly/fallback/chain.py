# Standard library imports
import asyncio
from collections.abc import Sequence
from typing import Optional

# Third-party imports
import structlog
from redis.asyncio import Redis
from telethon import TelegramClient

# Local imports
from fetchly.config import Settings
from fetchly.domain.enums import Platform
from fetchly.extractors.models import MediaResult
from fetchly.extractors.workspace import Workspace
from fetchly.fallback.base import HelperClient
from fetchly.fallback.bot import HelperBot
from fetchly.fallback.client import telegram_client
from fetchly.fallback.errors import (
    HelperError,
    HelperLoggedOutError,
    HelperRefusedError,
)
from fetchly.fallback.session_store import HelperSessionStore
from fetchly.queue.models import Job

log = structlog.stdlib.get_logger(__name__)


class HelperChain:
    """Asks the helper bots in order, on behalf of a regular Telegram account.

    A bot cannot write to a bot that has not opted in, hence the account
    (MTProto). The account's session is read from the store before every
    link, so a login through the API works without a restart.
    """

    def __init__(
        self,
        store: HelperSessionStore,
        bots: Sequence[HelperBot],
        *,
        api_id: int,
        api_hash: str,
    ) -> None:
        self._store = store
        self._bots = bots
        self._api_id = api_id
        self._api_hash = api_hash
        self._connecting = asyncio.Lock()
        self._session = ""
        self._client: Optional[TelegramClient] = None
        # Fetches in flight per client, keyed by id(client)
        self._users: dict[int, int] = {}
        # Clients of an earlier session that fetches still use
        self._retired: dict[int, TelegramClient] = {}

    @property
    def bots(self) -> list[str]:
        return [bot.username for bot in self._bots]

    async def fetch(self, job: Job) -> MediaResult:
        """Media from the first bot that has it, otherwise the last refusal.

        Raises HelperLoggedOutError when no account is logged in.
        """
        client = await self._connect()

        try:
            return await self._ask_bots(client, job)
        finally:
            await self._release(client)

    async def close(self) -> None:
        for retired in self._retired.values():
            await retired.disconnect()

        self._retired.clear()

        if self._client is not None:
            await self._client.disconnect()

    async def _ask_bots(self, client: HelperClient, job: Job) -> MediaResult:
        refusal: Optional[HelperRefusedError] = None

        for bot in self._bots:
            if not bot.supports(job.platform):
                continue

            try:
                return await bot.fetch(client, job)
            except Exception as error:
                if isinstance(error, HelperRefusedError):
                    refusal = error

                # Only our own messages
                # others may contain the link
                reason = (
                    str(error)
                    if isinstance(error, HelperError)
                    else type(error).__name__
                )
                log.warning(
                    "helper_failed",
                    helper=bot.username,
                    platform=job.platform.value,
                    error=reason,
                )

        raise refusal or HelperError("no helper had the media")

    async def _connect(self) -> TelegramClient:
        """The client of the stored session, counted as in use."""
        async with self._connecting:
            session = await self._store.load()
            if not session:
                raise HelperLoggedOutError("no account is logged in")

            client = self._client
            if client is None or session != self._session:
                await self._retire()
                client = telegram_client(
                    session, api_id=self._api_id, api_hash=self._api_hash
                )
                self._client, self._session = client, session

            if not client.is_connected():
                await client.connect()

            if not await client.is_user_authorized():
                raise HelperError("session is not authorized")

            key = id(client)
            self._users[key] = self._users.get(key, 0) + 1

            return client

    async def _retire(self) -> None:
        """Drop the client of the previous session.

        A fetch that still uses it finishes first, a new login must not cut
        it off.
        """
        old = self._client
        if old is None:
            return

        if self._users.get(id(old)):
            self._retired[id(old)] = old
        else:
            await old.disconnect()

    async def _release(self, client: TelegramClient) -> None:
        key = id(client)
        self._users[key] -= 1
        if self._users[key]:
            return

        del self._users[key]
        retired = self._retired.pop(key, None)
        if retired is not None:
            await retired.disconnect()


def build_helper(
    settings: Settings,
    redis: Redis,
    workspace: Workspace,
    store: HelperSessionStore,
) -> HelperChain:
    usernames: list[tuple[str, Optional[Platform]]] = [
        (settings.helper_bot, None),
        (settings.helper_bot_instagram, Platform.INSTAGRAM),
        (settings.helper_bot_tiktok, Platform.TIKTOK),
    ]

    bots = [
        HelperBot(
            redis,
            workspace,
            username=username,
            platform=platform,
            answer_timeout_seconds=settings.helper_timeout_seconds,
            download_timeout_seconds=settings.download_timeout_seconds,
            max_bytes=settings.max_file_size_bytes,
            max_items=settings.max_album_items,
        )
        for username, platform in usernames
        if username
    ]

    return HelperChain(
        store,
        bots,
        api_id=settings.telegram_api_id,
        api_hash=settings.telegram_api_hash.get_secret_value(),
    )
