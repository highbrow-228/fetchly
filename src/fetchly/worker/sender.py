# Standard library imports
import contextlib
import hashlib
from itertools import batched
from typing import Any, Optional

# Third-party imports
from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.types import (
    InputMediaPhoto,
    InputMediaVideo,
    MediaUnion,
    Message,
    ReplyParameters,
)
from pydantic import ValidationError
from redis.asyncio import Redis
from redis.exceptions import RedisError

# Local imports
from fetchly.cache.models import CachedItem
from fetchly.extractors.enums import MediaKind
from fetchly.queue.models import Job
from fetchly.ratelimit import SendLimiter
from fetchly.worker.config import worker_settings
from fetchly.worker.errors import SendError
from fetchly.worker.models import Outgoing, SendProgress


class MediaSender:
    def __init__(
        self,
        bot: Bot,
        limiter: SendLimiter,
        redis: Redis,
        *,
        progress_ttl_seconds: int,
    ) -> None:
        self._bot = bot
        self._limiter = limiter
        self._redis = redis
        self._progress_ttl = progress_ttl_seconds

    async def send(
        self, job: Job, items: list[Outgoing], caption: Optional[str] = None
    ) -> list[CachedItem]:
        """Send the items as one or more messages; returns what Telegram
        stored, in order.

        A post longer than one album goes out in parts. The parts that reached
        the chat are remembered, so when a later part fails and the job is
        retried, only the rest is sent.
        """
        key = _progress_key(job)
        sent = await self._sent_before(key, len(items))

        if sent:
            # The caption went out with the first part
            caption = None

        for chunk in batched(
            items[len(sent) :], worker_settings.telegram_album_size
        ):
            await self._limiter.acquire(job.chat_id, len(chunk))

            if len(chunk) == 1:
                sent.append(await self._send_single(job, chunk[0], caption))
            else:
                sent.extend(await self._send_album(job, chunk, caption))

            # Only the first message of a long album carries it
            caption = None

            if len(sent) < len(items):
                await self._remember(key, sent, len(items))

        with contextlib.suppress(RedisError):
            await self._redis.delete(key)

        return sent

    async def _sent_before(self, key: str, total: int) -> list[CachedItem]:
        """Items of this job already in the chat from an earlier attempt, if
        they are usable.
        """
        try:
            stored = await self._redis.get(key)
        except RedisError:
            return []

        if not stored:
            return []

        try:
            progress = SendProgress.model_validate_json(stored)
        except ValidationError:
            # Written by a version with another format
            # the worst case is a repeated album
            return []

        # Part of the same post only
        # with another number of files the post has changed
        if progress.total != total or not 0 < len(progress.items) < total:
            return []

        return list(progress.items)

    async def _remember(
        self, key: str, sent: list[CachedItem], total: int
    ) -> None:
        payload = SendProgress(total=total, items=sent).model_dump_json()

        with contextlib.suppress(
            RedisError
            # Without it the worst case is a repeated album
        ):
            await self._redis.set(key, payload, ex=self._progress_ttl)

    async def _send_single(
        self, job: Job, item: Outgoing, caption: Optional[str]
    ) -> CachedItem:
        common: dict[str, Any] = {
            "caption": caption,
            "parse_mode": ParseMode.HTML,
            "reply_parameters": _reply_to(job),
        }

        match item.kind:
            case MediaKind.PHOTO:
                message = await self._bot.send_photo(
                    job.chat_id, item.media, **common
                )
            case MediaKind.ANIMATION:
                message = await self._bot.send_animation(
                    job.chat_id, item.media, **common
                )
            case MediaKind.VIDEO:
                message = await self._bot.send_video(
                    job.chat_id,
                    item.media,
                    width=item.width,
                    height=item.height,
                    duration=item.duration,
                    supports_streaming=True,
                    **common,
                )

        return _sent_item(message)

    async def _send_album(
        self, job: Job, items: tuple[Outgoing, ...], caption: Optional[str]
    ) -> list[CachedItem]:
        media: list[MediaUnion] = [_input_media(item) for item in items]

        if (
            caption
            # Telegram shows the first item's caption under the whole album
        ):
            media[0] = media[0].model_copy(
                update={"caption": caption, "parse_mode": ParseMode.HTML}
            )

        messages = await self._bot.send_media_group(
            job.chat_id, media, reply_parameters=_reply_to(job)
        )

        return [_sent_item(message) for message in messages]


def _progress_key(job: Job) -> str:
    link = hashlib.sha256(job.url.encode()).hexdigest()

    return f"fetchly:sent:{job.chat_id}:{job.message_id}:{link}"


def _reply_to(job: Job) -> ReplyParameters:
    return ReplyParameters(
        message_id=job.message_id, allow_sending_without_reply=True
    )


def _input_media(item: Outgoing) -> InputMediaPhoto | InputMediaVideo:
    if item.kind is MediaKind.PHOTO:
        return InputMediaPhoto(media=item.media)

    return InputMediaVideo(
        media=item.media,
        width=item.width,
        height=item.height,
        duration=item.duration,
        supports_streaming=True,
    )


def _sent_item(message: Message) -> CachedItem:
    if message.photo:
        return CachedItem(
            kind=MediaKind.PHOTO, file_id=message.photo[-1].file_id
        )

    if message.video:
        return CachedItem(kind=MediaKind.VIDEO, file_id=message.video.file_id)

    # Telegram turns silent videos into animations
    if message.animation:
        return CachedItem(
            kind=MediaKind.ANIMATION, file_id=message.animation.file_id
        )

    raise SendError("no media in sent message")
