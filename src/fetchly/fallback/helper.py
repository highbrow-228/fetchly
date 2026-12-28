# Standard library imports
import asyncio
import contextlib
import hashlib
import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

# Third-party imports
import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from telethon import TelegramClient
from telethon.extensions import html
from telethon.sessions import StringSession
from telethon.tl import types

# Local imports
from fetchly.config import Settings
from fetchly.extractors import Workspace
from fetchly.extractors.enums import MediaKind
from fetchly.extractors.models import MediaItem, MediaResult
from fetchly.fallback.errors import (
    HelperError,
    HelperLoggedOutError,
    HelperRefusedError,
)
from fetchly.fallback.session_store import HelperSessionStore
from fetchly.links.enums import Platform
from fetchly.queue.models import Job

log = structlog.stdlib.get_logger(__name__)

_POLL_SECONDS = 2
# Albums and multi-part answers arrive as several messages
# wait until no more come
_SETTLE_SECONDS = 5
# After an unanswered link the lock is kept this long, so that a late answer
# is not mistaken for the answer to the next link
_LATE_ANSWER_SECONDS = 60
# How many answer timeouts a job waits for its turn
_QUEUE_TIMEOUTS = 3
_HISTORY_LIMIT = 50
# How the helpers start a refusal
# Any other text ("please wait", ads) is ignored
_REFUSAL_PREFIXES = (
    "помилка",
    "не вдалося",
    "ошибка",
    "не удалось",
    "error",
    "⛔",
    "❌",
    "🚫",
)
_REFUSAL_MAX_LENGTH = 1000
# Formatting the Bot API is sure to accept back
# the rest is sent as plain text
_CAPTION_ENTITIES = (
    types.MessageEntityBold,
    types.MessageEntityItalic,
    types.MessageEntityTextUrl,
)
_HIDE_BUTTONS = ("приховати", "скрыть", "hide")


class HelperBot:
    """Another downloader bot that is asked for a link in a private chat."""

    def __init__(
        self,
        redis: Redis,
        workspace: Workspace,
        *,
        username: str,
        platform: Optional[Platform] = None,
        answer_timeout_seconds: int,
        download_timeout_seconds: int,
        max_bytes: int,
        max_items: int,
    ) -> None:
        self._redis = redis
        self._workspace = workspace
        self.username = username
        # None = any platform
        self._platform = platform
        self._answer_timeout = answer_timeout_seconds
        self._download_timeout = download_timeout_seconds
        self._max_bytes = max_bytes
        self._max_items = max_items

    def supports(self, platform: Platform) -> bool:
        return self._platform is None or self._platform is platform

    async def fetch(self, client: Any, job: Job) -> MediaResult:
        messages = (await self._ask_in_turn(client, job.url))[
            : self._max_items
        ]

        if any(
            (message.file.size or 0) > self._max_bytes for message in messages
        ):
            raise HelperError("file too large")

        workdir = await self._workspace.create()

        try:
            async with asyncio.timeout(self._download_timeout):
                items = [
                    await self._save(
                        client,
                        message,
                        workdir / f"{number:03}{message.file.ext or ''}",
                    )
                    for number, message in enumerate(messages, 1)
                ]
        except BaseException:
            await self._workspace.discard(workdir)
            raise

        return MediaResult(
            platform=job.platform,
            # The answer does not name the post, the link itself identifies it
            media_id="helper:" + hashlib.sha256(job.url.encode()).hexdigest(),
            extractor=self.username,
            items=items,
            workdir=workdir,
            caption=_caption(messages, self.username),
        )

    async def _ask_in_turn(self, client: Any, url: str) -> list[Any]:
        """One link at a time across all workers: answers do not say which link
        they are for.
        """
        lock = self._redis.lock(
            f"fetchly:helper-lock:{self.username}",
            timeout=self._answer_timeout + _LATE_ANSWER_SECONDS,
            blocking_timeout=self._answer_timeout * _QUEUE_TIMEOUTS,
        )

        if not await lock.acquire():
            raise HelperError("busy")

        refusal: Optional[HelperRefusedError] = None
        messages: list[Any] = []

        try:
            async with asyncio.timeout(self._answer_timeout):
                messages = await self._ask(client, url)
        except HelperRefusedError as error:
            refusal = error
        except TimeoutError:
            raise HelperError(
                "no media in time"
                # The lock is left to expire
            ) from None

        with contextlib.suppress(RedisError):
            await lock.release()

        if refusal is not None:
            raise refusal

        return messages

    async def _ask(self, client: Any, url: str) -> list[Any]:
        question = await client.send_message(
            self.username, url, link_preview=False
        )
        seen: list[int] = []
        changed_at = time.monotonic()

        while True:
            await asyncio.sleep(_POLL_SECONDS)
            # Polling, not updates
            # it also sees "please wait" messages edited into media
            history = await client.get_messages(
                self.username, min_id=question.id, limit=_HISTORY_LIMIT
            )
            media = sorted(
                (
                    message
                    for message in history
                    if self._is_answer(message, question.id)
                ),
                key=lambda message: message.id,
            )
            ids = [message.id for message in media]

            if not media and (refusal := _refusal(history, question.id)):
                raise HelperRefusedError(refusal)

            if ids != seen:
                seen, changed_at = ids, time.monotonic()
            elif ids and time.monotonic() - changed_at >= _SETTLE_SECONDS:
                return media

    def _is_answer(self, message: Any, question_id: int) -> bool:
        if message.out or _kind(message) is None:
            return False

        if message.reply_to_msg_id is not None:
            return bool(message.reply_to_msg_id == question_id)

        # Not a reply
        # it may be an ad, unless it carries the helper's signature
        signed = (
            f"@{self.username}".lower() in (message.raw_text or "").lower()
        )

        return signed or not _has_ad_buttons(message)

    async def _save(self, client: Any, message: Any, path: Path) -> MediaItem:
        saved = await client.download_media(message, file=str(path))
        kind = _kind(message)
        if saved is None or kind is None:
            raise HelperError("download failed")

        file = message.file

        return MediaItem(
            kind=kind,
            path=Path(saved),
            width=file.width,
            height=file.height,
            duration=round(file.duration) if file.duration else None,
        )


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
        self._client: Any = None
        # Fetches in flight per client, keyed by id(client)
        self._users: dict[int, int] = {}
        # Clients of an earlier session that fetches still use
        self._retired: dict[int, Any] = {}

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

    async def _ask_bots(self, client: Any, job: Job) -> MediaResult:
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

    async def _connect(self) -> Any:
        """The client of the stored session, counted as in use."""
        async with self._connecting:
            session = await self._store.load()
            if not session:
                raise HelperLoggedOutError("no account is logged in")

            if session != self._session:
                await self._retire()
                self._client = TelegramClient(
                    StringSession(session),
                    self._api_id,
                    self._api_hash,
                    receive_updates=False,
                )
                self._session = session

            if not self._client.is_connected():
                await self._client.connect()

            if not await self._client.is_user_authorized():
                raise HelperError("session is not authorized")

            key = id(self._client)
            self._users[key] = self._users.get(key, 0) + 1

            return self._client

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

    async def _release(self, client: Any) -> None:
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
        api_hash=settings.telegram_api_hash,
    )


def _has_ad_buttons(message: Any) -> bool:
    """Ads have a link button or a "hide" one; media may have its own, e.g.
    "uncompressed".
    """
    buttons = [button for row in message.buttons or [] for button in row]

    return any(
        button.url or button.text.lower() in _HIDE_BUTTONS
        for button in buttons
    )


def _refusal(history: list[Any], question_id: int) -> Optional[str]:
    """Text of a reply to the link itself that says the media cannot be had."""
    for message in history:
        text = message.raw_text or ""

        if (
            not message.out
            and message.reply_to_msg_id == question_id
            and text.lower().startswith(_REFUSAL_PREFIXES)
        ):
            return str(text)

    return None


def _kind(message: Any) -> Optional[MediaKind]:
    # By the media type
    # `message.photo` is also set for link previews
    if isinstance(message.media, types.MessageMediaPhoto):
        return MediaKind.PHOTO

    if (
        not isinstance(message.media, types.MessageMediaDocument)
        or message.sticker
    ):
        return None

    if message.gif:
        return MediaKind.ANIMATION

    mime = message.file.mime_type or ""
    if mime.startswith("video/"):
        return MediaKind.VIDEO

    return (
        MediaKind.PHOTO
        if mime in ("image/jpeg", "image/png", "image/webp")
        else None
    )


def _caption(messages: list[Any], username: str) -> str:
    # Never None
    # the cache treats a missing caption as an outdated entry
    for message in messages:
        # A caption with only the helper's signature ("📎 @bot") is dropped
        if re.sub(r"\W", "", message.raw_text or "").lower() not in (
            "",
            username.lower(),
        ):
            entities = [
                entity
                for entity in message.entities or []
                if isinstance(entity, _CAPTION_ENTITIES)
            ]
            return str(html.unparse(message.raw_text, entities))

    return ""
