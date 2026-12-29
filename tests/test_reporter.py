# Standard library imports
import asyncio
from typing import Any, Optional

# Third-party imports
import pytest
from structlog.testing import capture_logs

# Local imports
from fetchly.extractors.enums import Result
from fetchly.links.enums import Platform
from fetchly.queue.models import Job
from fetchly.telemetry.metrics import Metrics
from fetchly.worker.models import Outcome
from fetchly.worker.reporter import Reporter


class FakeBot:
    def __init__(self) -> None:
        # chat, text and the message the text replies to
        self.replies: list[tuple[int, str, int]] = []

    async def set_message_reaction(
        self, chat_id: int, message_id: int, reaction: list[Any]
    ) -> None:
        return None

    async def send_message(
        self, chat_id: int, text: str, **options: Any
    ) -> None:
        self.replies.append(
            (chat_id, text, options["reply_parameters"].message_id)
        )


class FakeTracker:
    async def finish(
        self, chat_id: int, message_id: int, *, failed: bool
    ) -> Optional[bool]:
        return failed


class FakeChats:
    async def ensure(self, chat_id: int, chat_type: str) -> None:
        return None


class FakeDownloads:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def record(self, **row: Any) -> None:
        self.rows.append(row)


class FakeLoginAlert:
    async def refused(self, platform: Platform) -> None:
        return None

    async def succeeded(self, platform: Platform) -> None:
        return None


def _report(outcome: Outcome) -> tuple[FakeBot, FakeDownloads]:
    """The chat and the downloads table after a job ended with the outcome."""
    bot, downloads = FakeBot(), FakeDownloads()
    reporter = Reporter(
        bot=bot,
        tracker=FakeTracker(),
        chats=FakeChats(),
        downloads=downloads,
        metrics=Metrics(),
        login_alert=FakeLoginAlert(),
    )
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url="https://www.tiktok.com/@user/video/7412345678901234567",
        id="job-1",
    )
    asyncio.run(reporter.report(job, outcome))

    return bot, downloads


def _replies(outcome: Outcome) -> list[tuple[int, str, int]]:
    """What the chat got as text after a job ended with the outcome."""
    bot, _ = _report(outcome)

    return bot.replies


@pytest.mark.parametrize(
    ("result", "text"),
    [
        (Result.TOO_LARGE, "Не вийшло: файл завеликий."),
        (
            Result.NO_MEDIA,
            "Не вийшло: у цьому дописі не знайшлося ні фото, ні відео.",
        ),
        # No text of its own
        (Result.ERROR, "Не вийшло: сталася внутрішня помилка."),
    ],
)
def test_failed_job_gets_a_reply_that_says_why(
    result: Result, text: str
) -> None:
    assert _replies(Outcome(result=result)) == [(-1001, text, 7)]


def test_tool_details_follow_the_reason() -> None:
    outcome = Outcome(
        result=Result.TOO_LONG,
        detail="yt-dlp: error: first\ngallery-dl: [tiktok][error] second",
    )

    assert _replies(outcome) == [
        (
            -1001,
            "Не вийшло: відео задовге.\n\n"
            "Причина:\n"
            "yt-dlp: error: first\n"
            "gallery-dl: [tiktok][error] second",
            7,
        )
    ]


def test_helper_refusal_is_told_in_its_own_words() -> None:
    outcome = Outcome(
        result=Result.FAILED, helper_refusal="Помилка: відео недоступне"
    )

    assert _replies(outcome) == [
        (-1001, "Не вийшло. Помилка: відео недоступне", 7)
    ]


def test_helper_refusal_keeps_the_tool_details() -> None:
    outcome = Outcome(
        result=Result.FAILED,
        helper_refusal="Помилка: відео недоступне",
        detail="yt-dlp: error: first",
    )

    assert _replies(outcome) == [
        (
            -1001,
            "Не вийшло. Помилка: відео недоступне\n\n"
            "Причина:\n"
            "yt-dlp: error: first",
            7,
        )
    ]


def test_successful_job_gets_no_text_reply() -> None:
    # A detail alone must not produce a reply
    outcome = Outcome(result=Result.OK, detail="yt-dlp: error: first")

    assert _replies(outcome) == []


def test_finished_job_is_stored_and_logged_with_all_of_its_outcome() -> None:
    outcome = Outcome(
        result=Result.OK,
        own_failure=Result.FAILED,
        detail="yt-dlp: error: first",
        duration_ms=1500,
        size_bytes=2048,
    )

    with capture_logs() as logs:
        _, downloads = _report(outcome)

    assert downloads.rows == [
        {
            "job_id": "job-1",
            "chat_id": -1001,
            "platform": "tiktok",
            "result": "ok",
            "duration_ms": 1500,
            "size_bytes": 2048,
            "from_cache": False,
        }
    ]
    assert logs == [
        {
            "event": "job_finished",
            "log_level": "info",
            "chat_id": -1001,
            "platform": "tiktok",
            "result": "ok",
            "from_cache": False,
            "own_failure": "failed",
            "helper_refused": False,
            "detail": "yt-dlp: error: first",
            "duration_ms": 1500,
            "size_bytes": 2048,
        }
    ]


def test_link_quoted_by_the_helper_is_not_logged() -> None:
    # The helper writes its own text and may repeat the link in it
    link = "https://www.tiktok.com/@user/video/7412345678901234567"
    outcome = Outcome(
        result=Result.FAILED, helper_refusal=f"Помилка: {link} недоступне"
    )

    with capture_logs() as logs:
        _report(outcome)

    assert [entry["event"] for entry in logs] == ["job_finished"]
    assert link not in str(logs)
