# Standard library imports
import asyncio
from datetime import UTC, datetime
from typing import Any, Optional

# Third-party imports
from aiogram.types import Chat, Message, MessageEntity, User
from structlog.testing import capture_logs

# Local imports
from fetchly.gateway.intake import LinkIntake
from fetchly.queue.models import Job
from fetchly.telemetry import Metrics

_STORY = "https://www.instagram.com/stories/some_user/3141592653589793238"


class FakeBot:
    async def __call__(self, method: Any, *_: Any) -> bool:
        return True


class OpenAccess:
    async def allows(self, chat_id: int) -> bool:
        return True


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[Job] = []

    async def enqueue(self, job: Job) -> None:
        self.jobs.append(job)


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
