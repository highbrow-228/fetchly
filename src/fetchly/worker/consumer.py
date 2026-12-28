# Standard library imports
import asyncio
from typing import Optional

# Third-party imports
import structlog
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramEntityTooLarge,
    TelegramForbiddenError,
)
from redis.exceptions import RedisError

# Local imports
from fetchly.extractors.enums import Result
from fetchly.extractors.errors import ExtractionError
from fetchly.queue import JobQueue
from fetchly.queue.models import Delivery
from fetchly.worker.errors import SendError
from fetchly.worker.models import Outcome
from fetchly.worker.processor import JobProcessor
from fetchly.worker.reporter import Reporter

log = structlog.stdlib.get_logger(__name__)

# Seconds a failed job waits before its 2nd, 3rd and 4th try
# The last value repeats for later tries
# What a platform refuses now it often gives a little later
_RETRY_DELAYS_SECONDS = (10, 60, 300)
# Telegram refused the message itself
# downloading everything again changes nothing
_PERMANENT_ERRORS = (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramEntityTooLarge,
    SendError,
)


class Consumer:
    def __init__(
        self,
        queue: JobQueue,
        processor: JobProcessor,
        reporter: Reporter,
        *,
        max_attempts: int,
        heartbeat_seconds: int,
        idle_seconds: int,
    ) -> None:
        self._queue = queue
        self._processor = processor
        self._reporter = reporter
        self._max_attempts = max_attempts
        self._heartbeat_seconds = heartbeat_seconds
        self._idle_seconds = idle_seconds

    async def run(self, stop: asyncio.Event) -> None:
        """Process jobs one at a time until asked to stop; the current job is
        finished.
        """
        while not stop.is_set():
            try:
                delivery = await self._queue.next()
                if delivery is not None:
                    await self._handle(delivery)
            except RedisError:
                log.exception("queue_unavailable")
                await asyncio.sleep(self._idle_seconds)
            except Exception as error:
                # One bad job must not take the worker down
                # Only the type is logged, as in _attempt
                log.error("consumer_error", error=type(error).__name__)
                await asyncio.sleep(self._idle_seconds)

    async def _handle(self, delivery: Delivery) -> None:
        # A job past the limit keeps crashing its workers
        if delivery.attempt > self._max_attempts:
            await self._queue.bury(delivery)
            await self._reporter.report(
                delivery.job, Outcome(result=Result.ERROR)
            )

            return

        heartbeat = asyncio.create_task(self._beat(delivery))

        try:
            outcome, retryable = await self._attempt(delivery)
        finally:
            heartbeat.cancel()

        if retryable and delivery.attempt < self._max_attempts:
            delay = _RETRY_DELAYS_SECONDS[
                min(delivery.attempt, len(_RETRY_DELAYS_SECONDS)) - 1
            ]
            await self._queue.retry(delivery, delay)
            return

        if retryable:
            await self._queue.bury(delivery)
        else:
            await self._queue.ack(delivery)

        await self._reporter.report(delivery.job, outcome)

    async def _attempt(self, delivery: Delivery) -> tuple[Outcome, bool]:
        """Run the job. Returns its outcome and whether a failure is worth
        retrying.
        """
        job = delivery.job

        try:
            return await self._processor.process(job), False
        except ExtractionError as error:
            log.warning(
                "extraction_failed",
                chat_id=job.chat_id,
                platform=job.platform.value,
                result=error.result,
                attempts=[
                    {
                        "tool": attempt.tool,
                        "result": attempt.result,
                        "exit_code": attempt.returncode,
                        "error": attempt.detail,
                    }
                    for attempt in error.attempts or [error]
                ],
            )

            # A refusal from the helper bots does not end the job
            # What is refused now may be there on a later attempt
            # The bots are asked again then
            return (
                Outcome(
                    result=error.result,
                    helper_refusal=error.helper_refusal,
                    detail=_detail(error),
                ),
                error.retryable,
            )
        except Exception as error:
            # Only the error type is logged
            # Messages may contain the link
            log.warning(
                "job_error",
                chat_id=job.chat_id,
                platform=job.platform.value,
                error=type(error).__name__,
            )

            return (
                Outcome(result=Result.ERROR, detail=type(error).__name__),
                not isinstance(error, _PERMANENT_ERRORS),
            )

    async def _beat(self, delivery: Delivery) -> None:
        while True:
            await asyncio.sleep(self._heartbeat_seconds)

            try:
                await self._queue.heartbeat(delivery)
            except RedisError:
                log.warning("heartbeat_failed")


def _detail(error: ExtractionError) -> Optional[str]:
    """What every tool said about the link, one line per tool."""
    lines = [
        f"{attempt.tool}: {attempt.detail}"
        for attempt in error.attempts or [error]
        if attempt.detail
    ]

    return "\n".join(lines) or None
