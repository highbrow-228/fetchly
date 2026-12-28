import asyncio
import contextlib
import hashlib
import re
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError
from telethon import TelegramClient
from telethon.extensions import html
from telethon.sessions import StringSession
from telethon.tl import types

from fetchly.config import Settings
from fetchly.extractors import MediaItem, MediaKind, MediaResult, Workspace
from fetchly.links import Platform
from fetchly.queue import Job

log = structlog.stdlib.get_logger(__name__)

_POLL_SECONDS = 2
# Albums and multi-part answers arrive as several messages: wait until no more come.
_SETTLE_SECONDS = 5
# After an unanswered link the lock is kept this long, so that a late answer
# is not mistaken for the answer to the next link.
_LATE_ANSWER_SECONDS = 60
# How many answer timeouts a job waits for its turn.
_QUEUE_TIMEOUTS = 3
_HISTORY_LIMIT = 50
# How the helpers start a refusal. Any other text ("please wait", ads) is ignored.
_REFUSAL_PREFIXES = ("помилка", "не вдалося", "ошибка", "не удалось", "error", "⛔", "❌", "🚫")
_REFUSAL_MAX_LENGTH = 1000
# Formatting the Bot API is sure to accept back; the rest is sent as plain text.
_CAPTION_ENTITIES = (
    types.MessageEntityBold,
    types.MessageEntityItalic,
    types.MessageEntityTextUrl,
)
_HIDE_BUTTONS = ("приховати", "скрыть", "hide")


class HelperError(Exception):
    """The helper bot gave no usable media."""


class HelperRefusedError(HelperError):
    """The helper bot said it cannot get the media; `text` is its reason, for the user."""

    def __init__(self, text: str) -> None:
        super().__init__("refused")  # the text stays out of the logs: it may contain the link
        self.text = text[:_REFUSAL_MAX_LENGTH]


class HelperBot:
    """Another downloader bot that is asked for a link in a private chat."""

    def __init__(
        self,
        client: Any,
        redis: Redis,
        workspace: Workspace,
        *,
        username: str,
        platform: Platform | None = None,
        answer_timeout_seconds: int,
        download_timeout_seconds: int,
        max_bytes: int,
        max_items: int,
    ) -> None:
        self._client = client
        self._redis = redis
        self._workspace = workspace
        self.username = username
        self._platform = platform  # None = any
        self._answer_timeout = answer_timeout_seconds
        self._download_timeout = download_timeout_seconds
        self._max_bytes = max_bytes
        self._max_items = max_items

    def supports(self, platform: Platform) -> bool:
        return self._platform is None or self._platform is platform

    async def fetch(self, job: Job) -> MediaResult:
        messages = (await self._ask_in_turn(job.url))[: self._max_items]

        if any((message.file.size or 0) > self._max_bytes for message in messages):
            raise HelperError("file too large")

        workdir = await self._workspace.create()

        try:
            async with asyncio.timeout(self._download_timeout):
                items = [
                    await self._save(message, workdir / f"{number:03}{message.file.ext or ''}")
                    for number, message in enumerate(messages, 1)
                ]
        except BaseException:
            await self._workspace.discard(workdir)
            raise

        return MediaResult(
            platform=job.platform,
            # The answer does not name the post, so the link itself identifies it.
            media_id="helper:" + hashlib.sha256(job.url.encode()).hexdigest(),
            extractor=self.username,
            items=items,
            workdir=workdir,
            caption=_caption(messages, self.username),
        )

    async def _ask_in_turn(self, url: str) -> list[Any]:
        """One link at a time across all workers: answers do not say which link they are for."""
        lock = self._redis.lock(
            f"fetchly:helper-lock:{self.username}",
            timeout=self._answer_timeout + _LATE_ANSWER_SECONDS,
            blocking_timeout=self._answer_timeout * _QUEUE_TIMEOUTS,
        )

        if not await lock.acquire():
            raise HelperError("busy")

        refusal: HelperRefusedError | None = None
        messages: list[Any] = []

        try:
            async with asyncio.timeout(self._answer_timeout):
                messages = await self._ask(url)
        except HelperRefusedError as error:
            refusal = error
        except TimeoutError:
            raise HelperError("no media in time") from None  # the lock is left to expire

        with contextlib.suppress(RedisError):
            await lock.release()

        if refusal is not None:
            raise refusal

        return messages

    async def _ask(self, url: str) -> list[Any]:
        question = await self._client.send_message(self.username, url, link_preview=False)
        seen: list[int] = []
        changed_at = time.monotonic()

        while True:
            await asyncio.sleep(_POLL_SECONDS)
            # Polling, not updates: it also sees "please wait" messages edited into media.
            history = await self._client.get_messages(
                self.username, min_id=question.id, limit=_HISTORY_LIMIT
            )
            media = sorted(
                (message for message in history if self._is_answer(message, question.id)),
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

        # Not a reply: it may be an ad, unless it carries the helper's signature.
        signed = f"@{self.username}".lower() in (message.raw_text or "").lower()

        return signed or not _has_ad_buttons(message)

    async def _save(self, message: Any, path: Path) -> MediaItem:
        saved = await self._client.download_media(message, file=str(path))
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

    A bot cannot write to a bot that has not opted in, hence the account (MTProto).
    """

    def __init__(self, client: Any, bots: Sequence[HelperBot]) -> None:
        self._client = client
        self._bots = bots
        self._connecting = asyncio.Lock()

    async def fetch(self, job: Job) -> MediaResult:
        """Media from the first bot that has it, otherwise the last refusal."""
        await self._connect()
        refusal: HelperRefusedError | None = None

        for bot in self._bots:
            if not bot.supports(job.platform):
                continue

            try:
                return await bot.fetch(job)
            except Exception as error:
                if isinstance(error, HelperRefusedError):
                    refusal = error

                # Only our own messages: others may contain the link.
                reason = str(error) if isinstance(error, HelperError) else type(error).__name__
                log.warning(
                    "helper_failed", helper=bot.username, platform=job.platform.value, error=reason
                )

        raise refusal or HelperError("no helper had the media")

    async def close(self) -> None:
        await self._client.disconnect()

    async def _connect(self) -> None:
        async with self._connecting:
            if not self._client.is_connected():
                await self._client.connect()

            if not await self._client.is_user_authorized():
                raise HelperError("session is not authorized")


def build_helper(settings: Settings, redis: Redis, workspace: Workspace) -> HelperChain | None:
    """None when no account session is configured: the feature is off."""
    if not settings.helper_session:
        return None

    client = TelegramClient(
        StringSession(settings.helper_session),
        settings.telegram_api_id,
        settings.telegram_api_hash,
        receive_updates=False,
    )

    usernames: list[tuple[str, Platform | None]] = [
        (settings.helper_bot, None),
        (settings.helper_bot_instagram, Platform.INSTAGRAM),
        (settings.helper_bot_tiktok, Platform.TIKTOK),
    ]

    bots = [
        HelperBot(
            client,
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

    return HelperChain(client, bots)


def _has_ad_buttons(message: Any) -> bool:
    """Ads have a link button or a "hide" one; media may have its own, e.g. "uncompressed"."""
    buttons = [button for row in message.buttons or [] for button in row]

    return any(button.url or button.text.lower() in _HIDE_BUTTONS for button in buttons)


def _refusal(history: list[Any], question_id: int) -> str | None:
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


def _kind(message: Any) -> MediaKind | None:
    # By the media type: `message.photo` is also set for link previews.
    if isinstance(message.media, types.MessageMediaPhoto):
        return MediaKind.PHOTO

    if not isinstance(message.media, types.MessageMediaDocument) or message.sticker:
        return None

    if message.gif:
        return MediaKind.ANIMATION

    mime = message.file.mime_type or ""
    if mime.startswith("video/"):
        return MediaKind.VIDEO

    return MediaKind.PHOTO if mime in ("image/jpeg", "image/png", "image/webp") else None


def _caption(messages: list[Any], username: str) -> str:
    # Never None: the cache treats a missing caption as an outdated entry.
    for message in messages:
        # A caption that is only the helper's signature ("📎 @bot") is not worth keeping.
        if re.sub(r"\W", "", message.raw_text or "").lower() not in ("", username.lower()):
            entities = [
                entity for entity in message.entities or [] if isinstance(entity, _CAPTION_ENTITIES)
            ]
            return str(html.unparse(message.raw_text, entities))

    return ""
