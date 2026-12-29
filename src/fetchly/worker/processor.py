# Standard library imports
import asyncio
import contextlib
import time
from collections.abc import Mapping
from typing import Optional

# Third-party imports
import structlog
from aiogram.exceptions import TelegramBadRequest
from redis.asyncio import Redis
from redis.asyncio.lock import Lock
from redis.exceptions import LockNotOwnedError, RedisError

# Local imports
from fetchly.cache import FileIdCache
from fetchly.cache.models import CachedItem
from fetchly.domain.digest import url_digest
from fetchly.domain.enums import Result
from fetchly.extractors.errors import (
    ExtractionError,
    MediaTooLargeError,
    MediaTooLongError,
    PlatformBlockedError,
    PlatformPausedError,
)
from fetchly.extractors.models import MediaResult
from fetchly.extractors.registry import ExtractorRegistry
from fetchly.extractors.workspace import Workspace
from fetchly.fallback import HelperChain
from fetchly.fallback.errors import (
    HelperError,
    HelperLoggedOutError,
    HelperRefusedError,
)
from fetchly.materials.base import MaterialParser
from fetchly.materials.classify import classify
from fetchly.materials.enums import MaterialKind
from fetchly.queue.models import Job
from fetchly.ratelimit import PlatformPauser
from fetchly.telemetry import Metrics
from fetchly.worker.config import worker_settings
from fetchly.worker.errors import LockTimeoutError
from fetchly.worker.models import Outcome, Outgoing
from fetchly.worker.sender import MediaSender

log = structlog.stdlib.get_logger(__name__)

# The owner's own limits
# another bot must not be a way around them
_LIMIT_ERRORS = (MediaTooLargeError, MediaTooLongError)


class JobProcessor:
    def __init__(
        self,
        *,
        redis: Redis,
        cache: FileIdCache,
        pauser: PlatformPauser,
        registry: ExtractorRegistry,
        helper: Optional[HelperChain],
        parsers: Mapping[MaterialKind, MaterialParser],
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
        self._parsers = parsers
        self._workspace = workspace
        self._sender = sender
        self._metrics = metrics
        self._max_bytes = max_bytes
        self._lock_ttl = lock_ttl_seconds
        self._lock_wait = lock_wait_seconds

    async def process(self, job: Job) -> Outcome:
        if await self._send_cached(job):
            return Outcome(result=Result.OK, from_cache=True)

        lock = self._redis.lock(
            _lock_name(job.url),
            timeout=self._lock_ttl,
            blocking_timeout=self._lock_wait,
        )

        if not await lock.acquire():
            raise LockTimeoutError

        renewal = asyncio.create_task(self._keep(lock, job))

        try:
            # Whoever held the lock before us has probably filled the cache
            if await self._send_cached(job):
                return Outcome(result=Result.OK, from_cache=True)

            return await self._download_and_send(job)
        finally:
            renewal.cancel()

            # The job is done either way and the lock expires
            with contextlib.suppress(RedisError):
                await lock.release()

    async def _keep(self, lock: Lock, job: Job) -> None:
        """Renew the lock for as long as the job runs.

        Its lifetime is short, so the link of a dead worker is free soon; a
        job may take longer than that.
        """
        while True:
            await asyncio.sleep(self._lock_ttl / 3)

            try:
                await lock.reacquire()
            except LockNotOwnedError:
                # Another worker may download the link now
                # the job goes on, at worst the media is sent twice
                log.warning("url_lock_lost", platform=job.platform.value)
                return
            except RedisError as error:
                log.warning(
                    "url_lock_renewal_failed",
                    platform=job.platform.value,
                    error=type(error).__name__,
                )

    async def _send_cached(self, job: Job) -> bool:
        cached = await self._cache.get(job.url)
        if cached is None:
            return False

        try:
            await self._sender.send(
                job,
                [Outgoing.from_cache(item) for item in cached.items],
                cached.caption,
            )
        except TelegramBadRequest as error:
            if not any(
                marker in error.message.lower()
                for marker in worker_settings.stale_file_id_markers
            ):
                raise

            # Download it again instead
            log.info("cache_stale", platform=job.platform.value)
            await self._cache.forget(job.url)

            return False

        log.info(
            "cache_hit",
            platform=job.platform.value,
            items=[item.kind for item in cached.items],
        )

        return True

    async def _download_and_send(self, job: Job) -> Outcome:
        started = time.monotonic()
        media, own_failure = await self._download_or_ask(job)

        try:
            material = classify(job.url, media)
            media = await self._parsers[material].parse(media)

            # Building a video of the photos counts as download time
            elapsed = time.monotonic() - started
            self._metrics.download_seconds.labels(
                job.platform.value, media.extractor
            ).observe(elapsed)
            log.info(
                "material_parsed",
                platform=job.platform.value,
                material=material,
                items=[item.kind for item in media.items],
            )

            size = media.size_bytes

            # The tools' own size limit does not see HLS and DASH streams
            if any(
                item.path.stat().st_size > self._max_bytes
                for item in media.items
            ):
                raise MediaTooLargeError(media.extractor)

            sent = await self._sender.send(
                job,
                [Outgoing.from_file(item) for item in media.items],
                media.caption,
            )
        finally:
            await self._workspace.discard(media.workdir)

        log.info(
            "media_sent",
            platform=job.platform.value,
            items=[item.kind for item in sent],
            bytes=size,
        )
        await self._remember(job, media, sent)

        return Outcome(
            result=Result.OK,
            own_failure=own_failure,
            duration_ms=round(elapsed * 1000),
            size_bytes=size,
        )

    async def _download_or_ask(
        self, job: Job
    ) -> tuple[MediaResult, Optional[Result]]:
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

    async def _ask_helper(
        self, job: Job, error: ExtractionError
    ) -> Optional[MediaResult]:
        if self._helper is None or isinstance(error, _LIMIT_ERRORS):
            return None

        platform = job.platform.value

        try:
            media = await self._helper.fetch(job)
        except HelperLoggedOutError:
            # The feature is off until an account logs in, not a failure
            return None
        except HelperError as failure:
            if isinstance(failure, HelperRefusedError):
                error.helper_refusal = failure.text

            log.warning("helper_failed", platform=platform, error=str(failure))
        except Exception as failure:
            # Our own error is the one to report
            # Only the type is logged, messages may contain the link
            log.warning(
                "helper_failed",
                platform=platform,
                error=type(failure).__name__,
            )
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
            log.warning(
                "platform_paused", platform=job.platform.value, seconds=seconds
            )

            raise

        await self._pauser.succeeded(job.platform)

        return media

    async def _remember(
        self, job: Job, media: MediaResult, sent: list[CachedItem]
    ) -> None:
        # The media is already in the chat
        # a cache failure must not trigger a resend
        try:
            await self._cache.put(
                job.url, job.platform, media.media_id, sent, media.caption
            )
        except Exception:
            log.exception("cache_write_failed", platform=job.platform.value)


def _lock_name(url: str) -> str:
    return "fetchly:lock:" + url_digest(url)
