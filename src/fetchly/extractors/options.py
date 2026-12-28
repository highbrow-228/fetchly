# Standard library imports
import re

# Local imports
from fetchly.extractors.errors import (
    ExtractionError,
    ExtractionFailedError,
    LoginRequiredError,
    NoMediaError,
    PlatformBlockedError,
)

VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".webm", ".mkv"})
PHOTO_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})

# Signs in a tool's error lines that the platform is throttling
# Worth a pause
BLOCK_MARKERS = (
    "http error 429",
    "429 too many requests",
    "too many requests",
    "rate limit",
    "rate-limit",
    "not a bot",
    "challengeerror",
)
# Signs that this one post needs an account (private, age-gated)
# no reason to pause
LOGIN_MARKERS = (
    "login required",
    "login_required",
    "sign in to confirm",
    "requires authentication",
    "redirect to login page",
    "authenticationerror",
    "authorizationerror",
    "authrequired",
)
# Signs of a network hiccup
# the same link may well work on the next attempt
TRANSIENT_MARKERS = (
    "timed out",
    "timeout",
    "connection",
    "temporary failure",
    "http error 5",
)
# TikTok says these about deleted posts and about fresh ones alike
# A fresh post opens a minute later
# gallery-dl even exits with 0 after them
# Worth another try whatever the exit status
RETRY_LATER_MARKERS = (
    "ip address is blocked",
    "post not available",
)
# yt-dlp ends unexpected errors with a request to report them
# noise for the reader
_BOILERPLATE = "; please report this issue"
_URL = re.compile(r"\S*://\S*")
# Longest error text kept for the log, in characters
_DETAIL_LIMIT = 300


def failure(tool: str, returncode: int, tool_output: str) -> ExtractionError:
    """Why a tool run produced no media, judged by its exit status and
    lowercased output.
    """
    errors = _error_lines(tool_output)
    detail = (
        errors[-1].split(_BOILERPLATE)[0][:_DETAIL_LIMIT] if errors else None
    )
    error_type = _failure_type(returncode, "\n".join(errors))

    return error_type(tool, returncode, detail)


def _failure_type(returncode: int, errors: str) -> type[ExtractionError]:
    if _has_marker(errors, BLOCK_MARKERS):
        return PlatformBlockedError

    if _has_marker(errors, LOGIN_MARKERS):
        return LoginRequiredError

    if _has_marker(errors, RETRY_LATER_MARKERS):
        return ExtractionError

    if returncode == 0:
        return NoMediaError

    # Killed by a signal, or a network failure
    if returncode < 0 or _has_marker(errors, TRANSIENT_MARKERS):
        return ExtractionError

    return ExtractionFailedError


def _error_lines(tool_output: str) -> list[str]:
    """Error lines only, without URLs: other lines and slugs prove nothing."""
    return [
        _URL.sub("", line).strip()
        for line in tool_output.splitlines()
        if "error:" in line or "[error]" in line
    ]


def _has_marker(errors: str, markers: tuple[str, ...]) -> bool:
    return any(marker in errors for marker in markers)
