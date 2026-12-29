# Standard library imports
import re

# Local imports
from fetchly.extractors.config import extractors_settings
from fetchly.extractors.errors import (
    ExtractionError,
    ExtractionFailedError,
    LoginRequiredError,
    NoMediaError,
    PlatformBlockedError,
)


def failure(tool: str, returncode: int, tool_output: str) -> ExtractionError:
    """Why a tool run produced no media, judged by its exit status and
    lowercased output.
    """
    errors = _error_lines(tool_output)
    detail = (
        errors[-1].split(extractors_settings.error_boilerplate)[0][
            : extractors_settings.error_detail_limit
        ]
        if errors
        else None
    )
    error_type = _failure_type(returncode, "\n".join(errors))

    return error_type(tool, returncode, detail)


def _failure_type(returncode: int, errors: str) -> type[ExtractionError]:
    if _has_marker(errors, extractors_settings.block_markers):
        return PlatformBlockedError

    if _has_marker(errors, extractors_settings.login_markers):
        return LoginRequiredError

    if _has_marker(errors, extractors_settings.retry_later_markers):
        return ExtractionError

    if returncode == 0:
        return NoMediaError

    # Killed by a signal, or a network failure
    if returncode < 0 or _has_marker(
        errors, extractors_settings.transient_markers
    ):
        return ExtractionError

    return ExtractionFailedError


def _error_lines(tool_output: str) -> list[str]:
    """Error lines only, without URLs: other lines and slugs prove nothing."""
    return [
        re.sub(r"\S*://\S*", "", line).strip()
        for line in tool_output.splitlines()
        if "error:" in line or "[error]" in line
    ]


def _has_marker(errors: str, markers: tuple[str, ...]) -> bool:
    return any(marker in errors for marker in markers)
