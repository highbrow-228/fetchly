# Standard library imports
from typing import ClassVar, Optional

# Local imports
from fetchly.extractors.enums import Result


class ExtractionError(Exception):
    """Download failed. `result` is the outcome label for logs, metrics and the
    DB.
    """

    result: ClassVar[Result] = Result.FAILED
    retryable: ClassVar[bool] = True

    def __init__(
        self,
        tool: str,
        returncode: Optional[int] = None,
        detail: Optional[str] = None,
    ) -> None:
        super().__init__(tool)
        self.tool = tool
        self.returncode = returncode
        # The tool's last error line, without URLs
        self.detail = detail
        # Errors of every tool tried for the link, this one included
        # filled by the registry
        self.attempts: list[ExtractionError] = []
        # Why the helper bot refused the link too, in its own words
        # None = it was not asked or did not say
        self.helper_refusal: Optional[str] = None


class ExtractionTimeoutError(ExtractionError):
    result = Result.TIMEOUT


class NoMediaError(ExtractionError):
    result = Result.NO_MEDIA
    retryable = False


class MediaTooLargeError(ExtractionError):
    result = Result.TOO_LARGE
    retryable = False


class MediaTooLongError(ExtractionError):
    result = Result.TOO_LONG
    retryable = False


class ExtractionFailedError(ExtractionError):
    """The tool gave up on this link (deleted post, unsupported page); retrying
    is pointless.
    """

    retryable = False


class LoginRequiredError(ExtractionError):
    """Only a logged-in account sees this post: private or age-gated."""

    result = Result.LOGIN_REQUIRED
    retryable = False


class PlatformBlockedError(ExtractionError):
    """The platform is throttling us (HTTP 429, bot check)."""

    result = Result.BLOCKED
    retryable = False


class PlatformPausedError(ExtractionError):
    """The platform is on pause after a recent block; nothing was attempted."""

    result = Result.PAUSED
    retryable = False
