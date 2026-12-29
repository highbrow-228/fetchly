# Standard library imports
from collections.abc import Awaitable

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
from fetchly.worker.config import worker_settings
from fetchly.worker.models import Outcome
from fetchly.worker.texts import FAILURE_TEXTS, UNKNOWN_FAILURE_TEXT

log = structlog.stdlib.get_logger(__name__)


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
            from_cache=outcome.from_cache,
            own_failure=outcome.own_failure,
            # The text is the helper's own and may quote the link
            helper_refused=outcome.helper_refusal is not None,
            detail=outcome.detail,
            duration_ms=outcome.duration_ms,
            size_bytes=outcome.size_bytes,
        )
        # The job is acknowledged already, nothing runs these steps again
        # each one is tried whatever happened to the others
        await self._step(
            "reaction", self._react(job, failed=outcome.result != Result.OK)
        )
        await self._step("explanation", self._explain(job, outcome))
        await self._step("login_alert", self._watch_login(job, outcome))
        await self._persist(job, outcome)

    async def _step(self, name: str, work: Awaitable[None]) -> None:
        try:
            await work
        except Exception as error:
            # Only the type is logged, messages may contain the link
            log.error(
                "report_step_failed", step=name, error=type(error).__name__
            )

    async def _react(self, job: Job, *, failed: bool) -> None:
        any_failed = await self._tracker.finish(
            job.chat_id, job.message_id, failed=failed
        )
        if any_failed is None:
            # Other links of the same message are still in progress
            return

        reaction: list[ReactionTypeUnion] = []

        if any_failed:
            reaction.append(
                ReactionTypeEmoji(emoji=worker_settings.failure_reaction)
            )

        try:
            await self._bot.set_message_reaction(
                job.chat_id, job.message_id, reaction=reaction
            )
        except TelegramAPIError as error:
            log.warning(
                "reaction_failed",
                chat_id=job.chat_id,
                error=type(error).__name__,
            )

    async def _explain(self, job: Job, outcome: Outcome) -> None:
        if outcome.result == Result.OK:
            return

        text = FAILURE_TEXTS.get(outcome.result, UNKNOWN_FAILURE_TEXT)
        # The helper's own words are more specific than ours
        if outcome.helper_refusal:
            text = f"Не вийшло. {outcome.helper_refusal}"

        if outcome.detail:
            text += f"\n\nПричина:\n{outcome.detail}"

        try:
            await self._bot.send_message(
                job.chat_id,
                text,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
                reply_parameters=ReplyParameters(
                    message_id=job.message_id, allow_sending_without_reply=True
                ),
            )
        except TelegramAPIError as error:
            log.warning(
                "explanation_failed",
                chat_id=job.chat_id,
                error=type(error).__name__,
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
                job_id=job.id,
                chat_id=job.chat_id,
                platform=job.platform.value,
                result=outcome.result,
                duration_ms=outcome.duration_ms,
                size_bytes=outcome.size_bytes,
                from_cache=outcome.from_cache,
            )
        except Exception:
            log.exception("download_record_failed", chat_id=job.chat_id)
