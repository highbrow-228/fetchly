# Standard library imports
import contextlib

# Third-party imports
import structlog
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    LinkPreviewOptions,
    ReactionTypeEmoji,
    ReactionTypeUnion,
    ReplyParameters,
)
from redis.exceptions import RedisError

# Local imports
from fetchly.db import ChatRepository, DownloadRepository
from fetchly.extractors.enums import Result
from fetchly.queue import MessageTracker
from fetchly.queue.models import Job
from fetchly.telemetry import Metrics
from fetchly.worker.alerts import LoginAlert
from fetchly.worker.models import Outcome

log = structlog.stdlib.get_logger(__name__)

FAILURE_REACTION = "🤷"
_BLOCKED_TEXT = (
    "Не вийшло: платформа тимчасово блокує завантаження. Спробуйте пізніше."
)
_UNKNOWN_TEXT = "Не вийшло: сталася внутрішня помилка."
# Every failure gets a reply that says why
# results not listed here get _UNKNOWN_TEXT
FAILURE_TEXTS = {
    Result.FAILED: (
        "Не вийшло: платформа не віддала цей допис. Можливо, його видалено,"
        " приховано або він ще недоступний — спробуйте надіслати посилання"
        " пізніше."
    ),
    Result.NO_MEDIA: (
        "Не вийшло: у цьому дописі не знайшлося ні фото, ні відео."
    ),
    Result.TIMEOUT: "Не вийшло: завантаження тривало надто довго.",
    Result.LOGIN_REQUIRED: (
        "Не вийшло: цей допис видно лише після входу в акаунт."
    ),
    Result.TOO_LARGE: "Не вийшло: файл завеликий.",
    Result.TOO_LONG: "Не вийшло: відео задовге.",
    Result.BLOCKED: _BLOCKED_TEXT,
    Result.PAUSED: _BLOCKED_TEXT,
}


class Reporter:
    def __init__(
        self,
        *,
        bot: Bot,
        tracker: MessageTracker,
        chats: ChatRepository,
        downloads: DownloadRepository,
        metrics: Metrics,
        login_alert: LoginAlert,
    ) -> None:
        self._bot = bot
        self._tracker = tracker
        self._chats = chats
        self._downloads = downloads
        self._metrics = metrics
        self._login_alert = login_alert

    async def report(self, job: Job, outcome: Outcome) -> None:
        platform = job.platform.value
        cached = str(outcome.from_cache).lower()
        self._metrics.downloads.labels(platform, outcome.result, cached).inc()
        log.info(
            "job_finished",
            chat_id=job.chat_id,
            platform=platform,
            result=outcome.result,
        )
        await self._react(job, failed=outcome.result != Result.OK)
        await self._explain(job, outcome)
        await self._watch_login(job, outcome)
        await self._persist(job, outcome)

    async def _react(self, job: Job, *, failed: bool) -> None:
        any_failed = await self._tracker.finish(
            job.chat_id, job.message_id, failed=failed
        )
        if any_failed is None:
            # Other links of the same message are still in progress
            return

        reaction: list[ReactionTypeUnion] = []

        if any_failed:
            reaction.append(ReactionTypeEmoji(emoji=FAILURE_REACTION))

        with contextlib.suppress(TelegramAPIError):
            await self._bot.set_message_reaction(
                job.chat_id, job.message_id, reaction=reaction
            )

    async def _explain(self, job: Job, outcome: Outcome) -> None:
        if outcome.result == Result.OK:
            return

        text = FAILURE_TEXTS.get(outcome.result, _UNKNOWN_TEXT)
        # The helper's own words are more specific than ours
        if outcome.helper_refusal:
            text = f"Не вийшло. {outcome.helper_refusal}"

        if outcome.detail:
            text += f"\n\nПричина:\n{outcome.detail}"

        with contextlib.suppress(TelegramAPIError):
            await self._bot.send_message(
                job.chat_id,
                text,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
                reply_parameters=ReplyParameters(
                    message_id=job.message_id, allow_sending_without_reply=True
                ),
            )

    async def _watch_login(self, job: Job, outcome: Outcome) -> None:
        # Media from the helper bot says nothing about our cookies
        # our own failure does
        result = outcome.own_failure or outcome.result

        try:
            match result:
                case Result.LOGIN_REQUIRED:
                    await self._login_alert.refused(job.platform)
                # The cookies work or are not needed
                case Result.OK if not outcome.from_cache:
                    await self._login_alert.succeeded(job.platform)
        except RedisError:
            log.exception("login_alert_failed", platform=job.platform.value)

    async def _persist(self, job: Job, outcome: Outcome) -> None:
        try:
            await self._chats.ensure(job.chat_id, job.chat_type)

            await self._downloads.record(
                chat_id=job.chat_id,
                platform=job.platform.value,
                result=outcome.result,
                duration_ms=outcome.duration_ms,
                size_bytes=outcome.size_bytes,
                from_cache=outcome.from_cache,
            )
        except Exception:
            log.exception("download_record_failed", chat_id=job.chat_id)
