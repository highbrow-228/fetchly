# Standard library imports
from typing import Optional

# Third-party imports
import pytest

# Local imports
from fetchly.extractors.errors import (
    ExtractionError,
    LoginRequiredError,
    NoMediaError,
    PlatformBlockedError,
)
from fetchly.extractors.options import failure

_YTDLP_FRESH_POST = (
    "error: [tiktok] 7412345678901234567: your ip address is blocked from"
    " accessing this post"
)
_GALLERYDL_FRESH_POST = "[tiktok][error] requested post not available"


# The tools get lowercased output, as ProcessOutput.text gives it
@pytest.mark.parametrize(
    ("tool", "returncode", "tool_output"),
    [
        ("yt-dlp", 1, _YTDLP_FRESH_POST),
        ("yt-dlp", 0, _YTDLP_FRESH_POST),
        # gallery-dl exits with 0 after this line
        ("gallery-dl", 0, _GALLERYDL_FRESH_POST),
        ("gallery-dl", 4, _GALLERYDL_FRESH_POST),
    ],
)
def test_vague_tiktok_refusal_is_retryable_whatever_the_exit_status(
    tool: str, returncode: int, tool_output: str
) -> None:
    error = failure(tool, returncode, tool_output)

    assert (type(error), error.retryable) == (ExtractionError, True)


def test_region_lock_with_exit_zero_is_not_retried() -> None:
    error = failure(
        "gallery-dl",
        0,
        "[tiktok][error] region locked - try downloading with a vpn/proxy"
        " connection",
    )

    assert (type(error), error.retryable) == (NoMediaError, False)


def test_exit_zero_without_error_lines_means_no_media() -> None:
    error = failure(
        "gallery-dl", 0, "[tiktok][info] no results for the given post\n"
    )

    assert (type(error), error.retryable, error.detail) == (
        NoMediaError,
        False,
        None,
    )


def test_network_error_with_failed_exit_is_retryable() -> None:
    error = failure(
        "yt-dlp",
        1,
        "error: unable to download webpage: connection reset by peer",
    )

    assert (type(error), error.retryable) == (ExtractionError, True)


@pytest.mark.parametrize(
    ("tool_output", "expected"),
    [
        ("error: http error 429: too many requests", PlatformBlockedError),
        (
            "error: [instagram] c9xyz: login required to view this post",
            LoginRequiredError,
        ),
    ],
)
def test_block_and_login_markers_pick_their_own_error(
    tool_output: str, expected: type[ExtractionError]
) -> None:
    error = failure("yt-dlp", 1, tool_output)

    assert (type(error), error.retryable) == (expected, False)


@pytest.mark.parametrize(
    ("tool_output", "expected"),
    [
        # The last error line wins, other lines are dropped
        (
            "error: first attempt failed\n"
            "[download] retrying\n"
            "error: [tiktok] 741: unable to extract data\n"
            "[debug] done",
            "error: [tiktok] 741: unable to extract data",
        ),
        (
            "error: [tiktok] 741: unable to extract data; please report this"
            " issue on the tracker, filling out the issue template",
            "error: [tiktok] 741: unable to extract data",
        ),
        (
            "error: connection reset while opening"
            " https://www.tiktok.com/@user/video/741",
            "error: connection reset while opening",
        ),
        ("[tiktok] 741: downloading webpage", None),
    ],
)
def test_detail_is_the_last_error_line_without_links_and_report_tail(
    tool_output: str, expected: Optional[str]
) -> None:
    error = failure("yt-dlp", 1, tool_output)

    assert error.detail == expected
