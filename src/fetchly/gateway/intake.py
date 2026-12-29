# Standard library imports
import contextlib

# Third-party imports
import structlog
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, ReactionTypeEmoji, ReactionTypeUnion
from redis.exceptions import RedisError

# Local imports
from fetchly.gateway.access import ChatAccess
from fetchly.gateway.config import gateway_settings
from fetchly.gateway.entities import message_links
from fetchly.links.models import Link
from fetchly.queue import JobQueue, MessageTracker
from fetchly.queue.models import Job
from fetchly.ratelimit import IntakeLimiter
from fetchly.telemetry import Metrics

log = structlog.stdlib.get_logger(__name__)


class LinkIntake:
    def __init__(
        self,
        access: ChatAccess,
        queue: JobQueue,
        tracker: MessageTracker,
        limiter: IntakeLimiter,
        metrics: Metrics,
        *,
        max_links: int,
    ) -> None:
        self._access = access
        self._queue = queue
        self._tracker = tracker
        self._limiter = limiter
        self._metrics = metrics
        self._max_links = max_links

    async def __call__(self, message: Message) -> None:
        if _from_other_bot(message):
            return

        chat_id = message.chat.id
        if not await self._access.allows(chat_id):
            return

        user_id = message.from_user.id if message.from_user else chat_id
        links = message_links(message, self._max_links)
        accepted = [
            link
            for link in links
            if await self._within_limits(user_id, chat_id)
        ]
        if not accepted:
            return

        await self._react(
            message,
            [ReactionTypeEmoji(emoji=gateway_settings.accepted_reaction)],
        )
        await self._enqueue(message, accepted)

    async def _react(
        self, message: Message, reaction: list[ReactionTypeUnion]
    ) -> None:
        # The reaction is a courtesy, the link is handled without it
        try:
            await message.react(reaction)
        except TelegramAPIError as error:
            log.warning(
                "reaction_failed",
                chat_id=message.chat.id,
                error=type(error).__name__,
            )

    async def _within_limits(self, user_id: int, chat_id: int) -> bool:
        scope = await self._limiter.exceeded(user_id, chat_id)
        if scope is not None:
            self._metrics.rate_limited.labels(scope).inc()

        return scope is None

    async def _enqueue(self, message: Message, links: list[Link]) -> None:
        jobs = [
            Job(
                chat_id=message.chat.id,
                chat_type=message.chat.type,
                message_id=message.message_id,
                platform=link.platform,
                url=link.url,
            )
            for link in links
        ]

        try:
            await self._tracker.begin(
                message.chat.id, message.message_id, len(jobs)
            )
            await self._queue.enqueue_many(jobs)
        except RedisError as error:
            log.error(
                "enqueue_failed",
                chat_id=message.chat.id,
                links=len(jobs),
                error=type(error).__name__,
            )
            await self._take_back(message)

            return

        for job in jobs:
            log.info(
                "link_queued",
                job_id=job.id,
                chat_id=job.chat_id,
                platform=job.platform.value,
            )
            self._metrics.enqueued.labels(job.platform.value).inc()

    async def _take_back(self, message: Message) -> None:
        """Undo the promise made to the chat: no job will answer it."""
        # Redis has just failed and may fail again
        # the count then expires on its own
        with contextlib.suppress(RedisError):
            await self._tracker.forget(message.chat.id, message.message_id)

        await self._react(message, [])


def _from_other_bot(message: Message) -> bool:
    # Anonymous admins and channels also post through a service bot
    # Unlike a real bot they have a sender_chat
    return (
        message.from_user is not None
        and message.from_user.is_bot
        and message.sender_chat is None
    )
