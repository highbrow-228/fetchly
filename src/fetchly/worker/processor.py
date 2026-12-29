# Standard library imports
import time
from collections.abc import Mapping

# Third-party imports
import structlog
from aiogram.exceptions import TelegramBadRequest

# Local imports
from fetchly.cache import FileIdCache
from fetchly.cache.models import CachedItem
from fetchly.domain.enums import Result
from fetchly.extractors.errors import MediaTooLargeError
from fetchly.extractors.models import MediaResult
from fetchly.extractors.workspace import Workspace
from fetchly.materials.base import MaterialParser
from fetchly.materials.classify import classify
from fetchly.materials.enums import MaterialKind
from fetchly.queue.models import Job
from fetchly.telemetry import Metrics
from fetchly.worker.config import worker_settings
from fetchly.worker.fetcher import MediaFetcher
from fetchly.worker.models import Outcome, Outgoing
from fetchly.worker.sender import MediaSender
from fetchly.worker.url_lock import UrlLock

log = structlog.stdlib.get_logger(__name__)


class JobProcessor:
    def __init__(
        self,
        *,
        cache: FileIdCache,
        url_lock: UrlLock,
        fetcher: MediaFetcher,
        parsers: Mapping[MaterialKind, MaterialParser],
        workspace: Workspace,
        sender: MediaSender,
        metrics: Metrics,
        max_bytes: int,
    ) -> None:
        self._cache = cache
        self._url_lock = url_lock
        self._fetcher = fetcher
        self._parsers = parsers
        self._workspace = workspace
        self._sender = sender
        self._metrics = metrics
        self._max_bytes = max_bytes

    async def process(self, job: Job) -> Outcome:
        if await self._send_cached(job):
            return Outcome(result=Result.OK, from_cache=True)

        async with self._url_lock.hold(job):
            # Whoever held the lock before us has probably filled the cache
            if await self._send_cached(job):
                return Outcome(result=Result.OK, from_cache=True)

            return await self._download_and_send(job)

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
        media, own_failure = await self._fetcher.fetch(job)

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
