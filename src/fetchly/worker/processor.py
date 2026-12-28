import contextlib
import hashlib
import time

import structlog
from aiogram.exceptions import TelegramBadRequest
from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError

from fetchly.cache import CachedItem, FileIdCache
from fetchly.extractors import (
    ExtractionError,
    ExtractorRegistry,
    MediaResult,
    MediaTooLargeError,
    MediaTooLongError,
    PlatformBlockedError,
    PlatformPausedError,
    Workspace,
)
from fetchly.fallback import HelperChain, HelperError, HelperRefusedError
from fetchly.queue import Job
from fetchly.ratelimit import PlatformPauser
from fetchly.telemetry import Metrics
from fetchly.worker.sender import MediaSender, Outgoing

log = structlog.stdlib.get_logger(__name__)

RESULT_OK = "ok"
# Telegram's words for a file_id it no longer accepts (other 400s are about the chat).
_STALE_FILE_ID_MARKERS = ("file identifier", "file reference", "file_id")
# The owner's own limits: another bot must not be a way around them.
_LIMIT_ERRORS = (MediaTooLargeError, MediaTooLongError)


class LockTimeoutError(Exception):
    """Another worker held the link lock for too long."""


class Outcome(BaseModel, frozen=True):
    result: str = Field(
        description="How the job ended, e.g. ok, error, no_media; goes to logs, metrics and the DB"
    )
    from_cache: bool = Field(
        default=False, description="True if the media was sent from the cache, without downloading"
    )
    own_failure: str | None = Field(
        default=None,
        description="Why our own tools failed when the helper bot delivered the media instead; "
        "None = the helper bot was not needed",
    )
    helper_refusal: str | None = Field(
        default=None,
        description="Text the helper bot answered instead of media, shown to the user; "
        "None = no such answer",
    )
    detail: str | None = Field(
        default=None,
        description="What went wrong in the tools' own words, without links, shown to the user; "
        "None = nothing to add to the result",
    )
    duration_ms: int = Field(
        default=0,
        description="How long the download took, in milliseconds; 0 if nothing was downloaded",
    )
    size_bytes: int = Field(
        default=0,
        description="Total size of the downloaded files, in bytes; 0 if nothing was downloaded",
    )


class JobProcessor:
    def __init__(
        self,
        *,
        redis: Redis,
        cache: FileIdCache,
        pauser: PlatformPauser,
        registry: ExtractorRegistry,
        helper: HelperChain | None,
        workspace: Workspace,
        sender: MediaSender,
        metrics: Metrics,
        max_bytes: int,
        lock_ttl_seconds: int,
        lock_wait_seconds: int,
    ) -> None:
        self._redis = redis
        self._cache = cache
        self._pauser = pauser
        self._registry = registry
        self._helper = helper
        self._workspace = workspace
        self._sender = sender
        self._metrics = metrics
        self._max_bytes = max_bytes
        self._lock_ttl = lock_ttl_seconds
        self._lock_wait = lock_wait_seconds

    async def process(self, job: Job) -> Outcome:
        if await self._send_cached(job):
            return Outcome(result=RESULT_OK, from_cache=True)

        lock = self._redis.lock(
            _lock_name(job.url), timeout=self._lock_ttl, blocking_timeout=self._lock_wait
        )

        if not await lock.acquire():
            raise LockTimeoutError

        try:
            # Whoever held the lock before us has probably filled the cache.
            if await self._send_cached(job):
                return Outcome(result=RESULT_OK, from_cache=True)

            return await self._download_and_send(job)
        finally:
            with contextlib.suppress(RedisError):  # the job is done either way; the lock expires
                await lock.release()

    async def _send_cached(self, job: Job) -> bool:
        cached = await self._cache.get(job.url)
        if cached is None:
            return False

        try:
            await self._sender.send(
                job, [Outgoing.from_cache(item) for item in cached.items], cached.caption
            )
        except TelegramBadRequest as error:
            if not any(marker in error.message.lower() for marker in _STALE_FILE_ID_MARKERS):
                raise

            await self._cache.forget(job.url)  # download it again instead

            return False

        return True

    async def _download_and_send(self, job: Job) -> Outcome:
        started = time.monotonic()
        media, own_failure = await self._download_or_ask(job)
        elapsed = time.monotonic() - started
        self._metrics.download_seconds.labels(job.platform.value, media.extractor).observe(elapsed)

        try:
            size = media.size_bytes

            # The tools' own size limit does not see streamed formats (HLS/DASH).
            if any(item.path.stat().st_size > self._max_bytes for item in media.items):
                raise MediaTooLargeError(media.extractor)

            sent = await self._sender.send(
                job, [Outgoing.from_file(item) for item in media.items], media.caption
            )
        finally:
            await self._workspace.discard(media.workdir)

        await self._remember(job, media, sent)

        return Outcome(
            result=RESULT_OK,
            own_failure=own_failure,
            duration_ms=round(elapsed * 1000),
            size_bytes=size,
        )

    async def _download_or_ask(self, job: Job) -> tuple[MediaResult, str | None]:
        """Download the link; if that fails, get it from the helper bot.

        Returns the media and, when it came from the helper, our own failure.
        """
        try:
            return await self._download(job), None
        except ExtractionError as error:
            media = await self._ask_helper(job, error)
            if media is None:
                raise

            return media, error.result

    async def _ask_helper(self, job: Job, error: ExtractionError) -> MediaResult | None:
        # Once per link: retries of the job only repeat our own tools.
        if self._helper is None or job.attempt > 1 or isinstance(error, _LIMIT_ERRORS):
            return None

        platform = job.platform.value

        try:
            media = await self._helper.fetch(job)
        except HelperError as failure:
            if isinstance(failure, HelperRefusedError):
                error.helper_refusal = failure.text

            log.warning("helper_failed", platform=platform, error=str(failure))
        except Exception as failure:
            # Our own error is the one to report. Only the type: messages may contain the link.
            log.warning("helper_failed", platform=platform, error=type(failure).__name__)
        else:
            log.info(
                "helper_delivered",
                helper=media.extractor,
                platform=platform,
                own_result=error.result,
                error=error.detail,
            )
            return media

        return None

    async def _download(self, job: Job) -> MediaResult:
        if await self._pauser.is_paused(job.platform):
            raise PlatformPausedError(job.platform.value)

        try:
            media = await self._registry.extract(job.platform, job.url)
        except PlatformBlockedError:
            seconds = await self._pauser.block(job.platform)
            self._metrics.blocks.labels(job.platform.value).inc()
            log.warning("platform_paused", platform=job.platform.value, seconds=seconds)

            raise

        await self._pauser.succeeded(job.platform)

        return media

    async def _remember(self, job: Job, media: MediaResult, sent: list[CachedItem]) -> None:
        # The media is already in the chat: a cache failure must not trigger a resend.
        try:
            await self._cache.put(job.url, job.platform, media.media_id, sent, media.caption)
        except Exception:
            log.exception("cache_write_failed", platform=job.platform.value)


def _lock_name(url: str) -> str:
    return "fetchly:lock:" + hashlib.sha256(url.encode()).hexdigest()
