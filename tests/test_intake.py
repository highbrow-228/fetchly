# Standard library imports
import asyncio
from datetime import UTC, datetime
from typing import Any, Optional

# Third-party imports
import pytest
from aiogram.types import Chat, Message, MessageEntity, User
from redis.exceptions import ConnectionError as RedisConnectionError
from structlog.testing import capture_logs

# Local imports
from fetchly.gateway.intake import LinkIntake
from fetchly.queue.models import Job
from fetchly.telemetry import Metrics

_STORY = "https://www.instagram.com/stories/some_user/3141592653589793238"
_VIDEO = "https://tiktok.com/@user/video/7412345678901234567"


class FakeBot:
    async def __call__(self, method: Any, *_: Any) -> bool:
        return True


class OpenAccess:
    async def allows(self, chat_id: int) -> bool:
        return True


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[Job] = []

    async def enqueue_many(self, jobs: list[Job]) -> None:
        self.jobs.extend(jobs)


class FakeTracker:
    async def begin(self, chat_id: int, message_id: int, links: int) -> None:
        return None


class NoLimits:
    async def exceeded(self, user_id: int, chat_id: int) -> Optional[str]:
        return None


def test_queued_link_is_logged_under_the_id_of_its_job() -> None:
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
        text=_STORY,
        entities=[MessageEntity(type="url", offset=0, length=len(_STORY))],
    ).as_(FakeBot())

    with capture_logs() as logs:
        asyncio.run(intake(message))

    assert len(queue.jobs) == 1
    # Exact fields, so the link is in none of them
    assert logs == [
        {
            "event": "link_queued",
            "log_level": "info",
            "job_id": queue.jobs[0].id,
            "chat_id": -1001,
            "platform": "instagram",
        }
    ]


class Backend:
    """The bot, the queue and the tracker; notes the calls in order."""

    def __init__(self, broken: tuple[str, ...] = ()) -> None:
        self._broken = broken
        self.calls: list[tuple[str, Any]] = []

    def _note(self, name: str, value: Any) -> None:
        self.calls.append((name, value))
        if name in self._broken:
            raise RedisConnectionError("Connection refused")

    async def __call__(self, method: Any, *_: Any) -> bool:
        self._note("react", [item.emoji for item in method.reaction])

        return True

    async def begin(self, chat_id: int, message_id: int, jobs: int) -> None:
        self._note("begin", (chat_id, message_id, jobs))

    async def forget(self, chat_id: int, message_id: int) -> None:
        self._note("forget", (chat_id, message_id))

    async def enqueue_many(self, jobs: list[Job]) -> None:
        self._note("enqueue", [job.url for job in jobs])


def _take_two_links(backend: Backend) -> None:
    text = f"{_STORY} {_VIDEO}"
    intake = LinkIntake(
        OpenAccess(), backend, backend, NoLimits(), Metrics(), max_links=5
    )
    message = Message(
        message_id=7,
        date=datetime(2026, 1, 2, tzinfo=UTC),
        chat=Chat(id=-1001, type="supergroup"),
        from_user=User(id=1002, is_bot=False, first_name="User"),
        text=text,
        entities=[
            MessageEntity(type="url", offset=0, length=len(_STORY)),
            MessageEntity(
                type="url", offset=len(_STORY) + 1, length=len(_VIDEO)
            ),
        ],
    ).as_(backend)
    asyncio.run(intake(message))


def test_links_of_a_message_are_queued_together_after_the_reaction() -> None:
    backend = Backend()

    _take_two_links(backend)

    assert backend.calls == [
        ("react", ["👀"]),
        ("begin", (-1001, 7, 2)),
        (
            "enqueue",
            [
                # Links are queued without www
                "https://instagram.com/stories/some_user/3141592653589793238",
                "https://tiktok.com/@user/video/7412345678901234567",
            ],
        ),
    ]


@pytest.mark.parametrize(
    "broken",
    [("begin",), ("enqueue",), ("enqueue", "forget")],
    ids=["count", "queue", "queue and forget"],
)
def test_message_that_could_not_be_queued_loses_its_reaction(
    broken: tuple[str, ...],
) -> None:
    backend = Backend(broken)

    with capture_logs() as logs:
        _take_two_links(backend)

    reactions = [value for name, value in backend.calls if name == "react"]
    assert reactions == [["👀"], []]
    assert ("forget", (-1001, 7)) in backend.calls
    # Nothing is logged as queued
    assert logs == [
        {
            "event": "enqueue_failed",
            "log_level": "error",
            "chat_id": -1001,
            "links": 2,
            "error": "ConnectionError",
        }
    ]
