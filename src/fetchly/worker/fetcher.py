# Standard library imports
from typing import Optional

# Third-party imports
import structlog

# Local imports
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
from fetchly.fallback import HelperChain
from fetchly.fallback.errors import (
    HelperError,
    HelperLoggedOutError,
    HelperRefusedError,
)
from fetchly.queue.models import Job
from fetchly.ratelimit import PlatformPauser
from fetchly.telemetry import Metrics

log = structlog.stdlib.get_logger(__name__)

# The owner's own limits
# another bot must not be a way around them
_LIMIT_ERRORS = (MediaTooLargeError, MediaTooLongError)


class MediaFetcher:
    """Gets the media of a link: with the service's own tools, and from the
    helper bots when those fail.
    """

    def __init__(
        self,
        *,
        pauser: PlatformPauser,
        registry: ExtractorRegistry,
        helper: Optional[HelperChain],
        metrics: Metrics,
    ) -> None:
        self._pauser = pauser
        self._registry = registry
        self._helper = helper
        self._metrics = metrics

    async def fetch(self, job: Job) -> tuple[MediaResult, Optional[Result]]:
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
