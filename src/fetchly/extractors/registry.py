# Standard library imports
from collections.abc import Mapping, Sequence

# Third-party imports
import structlog

# Local imports
from fetchly.config import Settings
from fetchly.domain.enums import Platform
from fetchly.extractors.base import Extractor
from fetchly.extractors.errors import (
    ExtractionError,
    ExtractionTimeoutError,
    LoginRequiredError,
    MediaTooLargeError,
    MediaTooLongError,
    NoMediaError,
    PlatformBlockedError,
)
from fetchly.extractors.gallerydl import GalleryDlExtractor
from fetchly.extractors.models import ExtractorOptions, MediaResult
from fetchly.extractors.workspace import Workspace
from fetchly.extractors.ytdlp import YtDlpExtractor

log = structlog.stdlib.get_logger(__name__)

# After these no other backend is tried
# It would hit the same size or length limit,
# hammer a throttling platform or spend a second timeout
_FINAL_ERRORS = (
    MediaTooLargeError,
    MediaTooLongError,
    PlatformBlockedError,
    ExtractionTimeoutError,
)


class ExtractorRegistry:
    def __init__(self, chains: Mapping[Platform, Sequence[Extractor]]) -> None:
        self._chains = chains

    async def extract(self, platform: Platform, url: str) -> MediaResult:
        """Try the platform's extractors in order; the first success wins."""
        errors: list[ExtractionError] = []

        for extractor in self._chains.get(platform, ()):
            if not extractor.supports(url):
                continue

            try:
                media = await extractor.extract(url)
            except ExtractionError as error:
                errors.append(error)
                log.warning(
                    "extractor_failed",
                    platform=platform.value,
                    tool=extractor.name,
                    result=error.result,
                    exit_code=error.returncode,
                    error=error.detail,
                )
                # The log shows what every tool said
                error.attempts = errors

                if isinstance(error, _FINAL_ERRORS):
                    raise
            else:
                log.info(
                    "extractor_succeeded",
                    platform=platform.value,
                    tool=extractor.name,
                    media_id=media.media_id,
                    items=[
                        {
                            "kind": item.kind,
                            "bytes": item.path.stat().st_size,
                            "seconds": item.duration,
                        }
                        for item in media.items
                    ],
                    has_sound=media.sound is not None,
                    is_story=media.is_story,
                )

                return media

        raise _most_relevant(errors)


def _most_relevant(errors: list[ExtractionError]) -> ExtractionError:
    if not errors:
        return NoMediaError("no extractor")

    # A retry may still succeed
    # failing that, "needs login" says more than a bare failure
    retryable = next((error for error in errors if error.retryable), None)
    needs_login = next(
        (error for error in errors if isinstance(error, LoginRequiredError)),
        None,
    )

    return retryable or needs_login or errors[-1]


def build_registry(
    settings: Settings, workspace: Workspace
) -> ExtractorRegistry:
    """Default order: yt-dlp first, gallery-dl as the fallback for photo posts.

    To plug in another backend, implement `Extractor` and add it to the chains
    here.
    """
    options = ExtractorOptions(
        timeout_seconds=settings.download_timeout_seconds,
        max_bytes=settings.max_file_size_bytes,
        max_duration_seconds=settings.max_duration_seconds,
        max_height=settings.max_video_height,
        max_items=settings.max_album_items,
        proxies=settings.proxies,
    )

    ytdlp = YtDlpExtractor(options, workspace)
    gallerydl = GalleryDlExtractor(options, workspace)

    return ExtractorRegistry(dict.fromkeys(Platform, (ytdlp, gallerydl)))
