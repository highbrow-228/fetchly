# Standard library imports
import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Optional

# Third-party imports
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, MessageEntity, User
from structlog.testing import capture_logs

# Local imports
from fetchly.extractors.enums import Result
from fetchly.gateway.intake import LinkIntake
from fetchly.links.enums import Platform
from fetchly.queue.models import Job
from fetchly.telemetry import Metrics
from fetchly.worker.models import Outcome
from fetchly.worker.reporter import Reporter

_LINK = "https://tiktok.com/@user/video/7412345678901234567"
# Telegram may quote the message, so the text must stay out of the log
_REFUSAL = TelegramBadRequest(
    SendMessage(chat_id=-1001, text=_LINK), f"Bad Request: {_LINK}"
)


class RefusingBot:
    """Refuses reactions, messages or neither."""

    def __init__(self, *, reactions: bool = False, messages: bool = False):
        self._reactions = reactions
        self._messages = messages
        self.replies: list[str] = []

    async def __call__(self, method: Any, *_: Any) -> bool:
        if self._reactions:
            raise _REFUSAL

        return True

    async def set_message_reaction(
        self, chat_id: int, message_id: int, reaction: list[Any]
    ) -> None:
        if self._reactions:
            raise _REFUSAL

    async def send_message(
        self, chat_id: int, text: str, **options: Any
    ) -> None:
        if self._messages:
            raise _REFUSAL

        self.replies.append(text)


class FakeTracker:
    async def begin(self, chat_id: int, message_id: int, jobs: int) -> None:
        return None

    async def finish(
        self, chat_id: int, message_id: int, *, failed: bool
    ) -> Optional[bool]:
        return failed


class OpenAccess:
    async def allows(self, chat_id: int) -> bool:
        return True


class NoLimits:
    async def exceeded(self, user_id: int, chat_id: int) -> Optional[str]:
        return None


class FakeQueue:
    def __init__(self) -> None:
        self.links: list[str] = []

    async def enqueue_many(self, jobs: Sequence[Job]) -> None:
        self.links += [job.url for job in jobs]


class FakeChats:
    async def ensure(self, chat_id: int, chat_type: str) -> None:
        return None


class FakeDownloads:
    def __init__(self) -> None:
        self.results: list[tuple[str, str]] = []

    async def record(self, *, job_id: str, result: str, **_: Any) -> None:
        self.results.append((job_id, result))


class FakeLoginAlert:
    async def refused(self, platform: Platform) -> None:
        return None

    async def succeeded(self, platform: Platform) -> None:
        return None


def _report_failure(bot: RefusingBot) -> FakeDownloads:
    downloads = FakeDownloads()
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
        url=_LINK,
        id="job-1",
    )
    asyncio.run(reporter.report(job, Outcome(result=Result.TOO_LARGE)))

    return downloads


def _failures(logs: list[Any]) -> list[Any]:
    return [entry for entry in logs if entry["log_level"] != "info"]


def test_link_is_queued_when_telegram_refuses_the_reaction() -> None:
    queue = FakeQueue()
    intake = LinkIntake(
        OpenAccess(),
        queue,
        FakeTracker(),
        NoLimits(),
        Metrics(),
        max_links=5,
    )
    message = Message(
        message_id=7,
        date=datetime(2026, 1, 2, tzinfo=UTC),
        chat=Chat(id=-1001, type="supergroup"),
        from_user=User(id=1002, is_bot=False, first_name="User"),
        text=_LINK,
        entities=[MessageEntity(type="url", offset=0, length=len(_LINK))],
    ).as_(RefusingBot(reactions=True))

    with capture_logs() as logs:
        asyncio.run(intake(message))

    assert queue.links == [_LINK]
    # Exact fields, so neither the error text nor the link is in them
    assert _failures(logs) == [
        {
            "event": "reaction_failed",
            "log_level": "warning",
            "chat_id": -1001,
            "error": "TelegramBadRequest",
        }
    ]


def test_refused_reaction_keeps_the_explanation_and_the_record() -> None:
    bot = RefusingBot(reactions=True)

    with capture_logs() as logs:
        downloads = _report_failure(bot)

    assert bot.replies == ["Не вийшло: файл завеликий."]
    assert downloads.results == [("job-1", "too_large")]
    assert _failures(logs) == [
        {
            "event": "reaction_failed",
            "log_level": "warning",
            "chat_id": -1001,
            "error": "TelegramBadRequest",
        }
    ]


def test_refused_explanation_is_logged_and_keeps_the_record() -> None:
    with capture_logs() as logs:
        downloads = _report_failure(RefusingBot(messages=True))

    assert downloads.results == [("job-1", "too_large")]
    assert _failures(logs) == [
        {
            "event": "explanation_failed",
            "log_level": "warning",
            "chat_id": -1001,
            "error": "TelegramBadRequest",
        }
    ]
