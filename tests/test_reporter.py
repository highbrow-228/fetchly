# Standard library imports
import asyncio
from typing import Any, Optional

# Third-party imports
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from structlog.testing import capture_logs

# Local imports
from fetchly.extractors.enums import Result
from fetchly.links.enums import Platform
from fetchly.queue.models import Job
from fetchly.telemetry.metrics import Metrics
from fetchly.worker.models import Outcome
from fetchly.worker.reporter import Reporter


class FakeBot:
    def __init__(self, error: Optional[Exception] = None) -> None:
        self._error = error
        # chat, text and the message the text replies to
        self.replies: list[tuple[int, str, int]] = []

    async def set_message_reaction(
        self, chat_id: int, message_id: int, reaction: list[Any]
    ) -> None:
        return None

    async def send_message(
        self, chat_id: int, text: str, **options: Any
    ) -> None:
        if self._error:
            raise self._error

        self.replies.append(
            (chat_id, text, options["reply_parameters"].message_id)
        )


class FakeTracker:
    def __init__(self, error: Optional[Exception] = None) -> None:
        self._error = error

    async def finish(
        self, chat_id: int, message_id: int, *, failed: bool
    ) -> Optional[bool]:
        if self._error:
            raise self._error

        return failed


class FakeChats:
    async def ensure(self, chat_id: int, chat_type: str) -> None:
        return None


class FakeDownloads:
    def __init__(self, error: Optional[Exception] = None) -> None:
        self._error = error
        self.rows: list[dict[str, Any]] = []

    async def record(self, **row: Any) -> None:
        if self._error:
            raise self._error

        self.rows.append(row)


class FakeLoginAlert:
    def __init__(self, error: Optional[Exception] = None) -> None:
        self._error = error
        self.refusals: list[Platform] = []

    async def refused(self, platform: Platform) -> None:
        if self._error:
            raise self._error

        self.refusals.append(platform)

    async def succeeded(self, platform: Platform) -> None:
        return None


def _report(
    outcome: Outcome,
    *,
    bot: Optional[FakeBot] = None,
    tracker: Optional[FakeTracker] = None,
    downloads: Optional[FakeDownloads] = None,
    login_alert: Optional[FakeLoginAlert] = None,
) -> tuple[FakeBot, FakeDownloads]:
    """The chat and the downloads table after a job ended with the outcome."""
    bot = bot or FakeBot()
    downloads = downloads or FakeDownloads()
    reporter = Reporter(
        bot=bot,
        tracker=tracker or FakeTracker(),
        chats=FakeChats(),
        downloads=downloads,
        metrics=Metrics(),
        login_alert=login_alert or FakeLoginAlert(),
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


def test_redis_failure_on_the_reaction_does_not_cancel_the_rest() -> None:
    login_alert = FakeLoginAlert()

    bot, downloads = _report(
        Outcome(result=Result.LOGIN_REQUIRED),
        tracker=FakeTracker(RedisConnectionError("Connection refused")),
        login_alert=login_alert,
    )

    assert bot.replies == [
        (-1001, "Не вийшло: цей допис видно лише після входу в акаунт.", 7)
    ]
    assert login_alert.refusals == [Platform.TIKTOK]
    assert [(row["job_id"], row["result"]) for row in downloads.rows] == [
        ("job-1", "login_required")
    ]


def test_unexpected_failure_of_the_reply_does_not_cancel_the_rest() -> None:
    login_alert = FakeLoginAlert()

    _, downloads = _report(
        Outcome(result=Result.LOGIN_REQUIRED),
        bot=FakeBot(RuntimeError("Session is closed")),
        login_alert=login_alert,
    )

    assert login_alert.refusals == [Platform.TIKTOK]
    assert [(row["job_id"], row["result"]) for row in downloads.rows] == [
        ("job-1", "login_required")
    ]


def test_unexpected_failure_of_the_login_alert_keeps_the_record() -> None:
    _, downloads = _report(
        Outcome(result=Result.LOGIN_REQUIRED),
        login_alert=FakeLoginAlert(RuntimeError("Session is closed")),
    )

    assert [(row["job_id"], row["result"]) for row in downloads.rows] == [
        ("job-1", "login_required")
    ]


@pytest.mark.parametrize(
    ("broken", "step", "error"),
    [
        (
            {"tracker": FakeTracker(RedisConnectionError("secret"))},
            "reaction",
            "ConnectionError",
        ),
        (
            {"bot": FakeBot(RuntimeError("secret"))},
            "explanation",
            "RuntimeError",
        ),
        (
            {"login_alert": FakeLoginAlert(RuntimeError("secret"))},
            "login_alert",
            "RuntimeError",
        ),
    ],
    ids=["reaction", "explanation", "login alert"],
)
def test_failed_step_is_logged_by_name_without_the_error_text(
    broken: dict[str, Any], step: str, error: str
) -> None:
    with capture_logs() as logs:
        _report(Outcome(result=Result.LOGIN_REQUIRED), **broken)

    # Exact fields, so the text of the error is in none of them
    assert [entry for entry in logs if entry["event"] != "job_finished"] == [
        {
            "event": "report_step_failed",
            "log_level": "error",
            "step": step,
            "error": error,
        }
    ]


def test_redis_failure_of_the_login_alert_is_logged_as_its_own_event() -> None:
    with capture_logs() as logs:
        _, downloads = _report(
            Outcome(result=Result.LOGIN_REQUIRED),
            login_alert=FakeLoginAlert(RedisConnectionError("refused")),
        )

    assert [
        (entry["event"], entry.get("platform"))
        for entry in logs
        if entry["event"] != "job_finished"
    ] == [("login_alert_failed", "tiktok")]
    assert [row["job_id"] for row in downloads.rows] == ["job-1"]


def test_failure_of_the_record_is_logged_as_its_own_event() -> None:
    with capture_logs() as logs:
        _report(
            Outcome(result=Result.LOGIN_REQUIRED),
            downloads=FakeDownloads(OSError("refused")),
        )

    assert [
        (entry["event"], entry.get("chat_id"))
        for entry in logs
        if entry["event"] != "job_finished"
    ] == [("download_record_failed", -1001)]
