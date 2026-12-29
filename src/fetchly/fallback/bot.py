# Standard library imports
import asyncio
import contextlib
import time
from pathlib import Path
from typing import Optional

# Third-party imports
from redis.asyncio import Redis
from redis.exceptions import RedisError

# Local imports
from fetchly.domain.digest import url_digest
from fetchly.domain.enums import Platform
from fetchly.extractors.models import MediaItem, MediaResult
from fetchly.extractors.workspace import Workspace
from fetchly.fallback.base import HelperClient, HelperMessage
from fetchly.fallback.config import fallback_settings
from fetchly.fallback.errors import HelperError, HelperRefusedError
from fetchly.fallback.messages import (
    caption_of,
    has_ad_buttons,
    media_kind,
    refusal_text,
)
from fetchly.queue.models import Job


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

    async def fetch(self, client: HelperClient, job: Job) -> MediaResult:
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
            media_id="helper:" + url_digest(job.url),
            extractor=self.username,
            items=items,
            workdir=workdir,
            caption=caption_of(messages, self.username),
        )

    async def _ask_in_turn(
        self, client: HelperClient, url: str
    ) -> list[HelperMessage]:
        """One link at a time across all workers: answers do not say which link
        they are for.
        """
        lock = self._redis.lock(
            f"fetchly:helper-lock:{self.username}",
            timeout=self._answer_timeout
            + fallback_settings.late_answer_seconds,
            blocking_timeout=self._answer_timeout
            * fallback_settings.queue_timeouts,
        )

        if not await lock.acquire():
            raise HelperError("busy")

        refusal: Optional[HelperRefusedError] = None
        messages: list[HelperMessage] = []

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

    async def _ask(
        self, client: HelperClient, url: str
    ) -> list[HelperMessage]:
        question = await client.send_message(
            self.username, url, link_preview=False
        )
        seen: list[int] = []
        changed_at = time.monotonic()

        while True:
            await asyncio.sleep(fallback_settings.poll_seconds)
            # Polling, not updates
            # it also sees "please wait" messages edited into media
            history = await client.get_messages(
                self.username,
                min_id=question.id,
                limit=fallback_settings.history_limit,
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

            if not media and (refusal := refusal_text(history, question.id)):
                raise HelperRefusedError(refusal)

            if ids != seen:
                seen, changed_at = ids, time.monotonic()
            elif (
                ids
                and time.monotonic() - changed_at
                >= fallback_settings.settle_seconds
            ):
                return media

    def _is_answer(self, message: HelperMessage, question_id: int) -> bool:
        if message.out or media_kind(message) is None:
            return False

        if message.reply_to_msg_id is not None:
            return bool(message.reply_to_msg_id == question_id)

        # Not a reply
        # it may be an ad, unless it carries the helper's signature
        signed = (
            f"@{self.username}".lower() in (message.raw_text or "").lower()
        )

        return signed or not has_ad_buttons(message)

    async def _save(
        self, client: HelperClient, message: HelperMessage, path: Path
    ) -> MediaItem:
        saved = await client.download_media(message, file=str(path))
        kind = media_kind(message)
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
