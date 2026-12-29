# Standard library imports
import asyncio
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, tzinfo
from typing import Any, Optional

# Third-party imports
import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.types import Update

# Local imports
from fetchly.db.models import PlatformStats
from fetchly.gateway.app import build_dispatcher
from fetchly.gateway.commands import StatsCommand

_OWNER = 1001


class FakeSession(BaseSession):
    """Session of the bot; keeps what the bot sends."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[tuple[int, str]] = []

    async def close(self) -> None:
        return None

    async def make_request(
        self, bot: Bot, method: Any, *_: Any, **__: Any
    ) -> Any:
        self.sent.append((method.chat_id, method.text))

    async def stream_content(
        self, *_: Any, **__: Any
    ) -> AsyncGenerator[bytes, None]:
        raise AssertionError("no download is expected")
        yield b""


class FakeDownloads:
    def __init__(self, stats: list[PlatformStats]) -> None:
        self._stats = stats
        self.since: list[datetime] = []

    async def stats_since(self, since: datetime) -> list[PlatformStats]:
        self.since.append(since)

        return self._stats


class FakeQueue:
    async def length(self) -> int:
        return 7

    async def dead_length(self) -> int:
        return 2


class Ignored:
    """Handler of the updates these tests are not about."""

    async def __call__(self, event: Any) -> None:
        return None


class FixedClock(datetime):
    @classmethod
    def now(cls, tz: Optional[tzinfo] = None) -> "FixedClock":
        return cls(2026, 1, 2, 12, 30, tzinfo=tz)


def _send(
    text: str, downloads: FakeDownloads, *, user_id: int = _OWNER
) -> list[tuple[int, str]]:
    """What the bot sent after the command: the chat and the text."""
    session = FakeSession()
    dispatcher = build_dispatcher(
        Ignored(), StatsCommand(downloads, FakeQueue()), Ignored(), _OWNER
    )
    update = Update.model_validate(
        {
            "update_id": 1,
            "message": {
                "message_id": 7,
                "date": 1767323045,
                "chat": {"id": -1001, "type": "supergroup"},
                "from": {"id": user_id, "is_bot": False, "first_name": "U"},
                "text": text,
                "entities": [
                    {"type": "bot_command", "offset": 0, "length": len(text)}
                ],
            },
        }
    )
    asyncio.run(
        dispatcher.feed_update(Bot("123456:token", session=session), update)
    )

    return session.sent


@pytest.mark.parametrize("command", ["/start", "/help"])
def test_anyone_gets_the_help(command: str) -> None:
    assert _send(command, FakeDownloads([]), user_id=2002) == [
        (
            -1001,
            "Я завантажую медіа за посиланнями з TikTok, Instagram, YouTube,"
            " X, Reddit і Facebook.\n\nДодайте мене до групи і надішліть"
            " посилання: я відповім відео або альбомом.",
        )
    ]


def test_stats_list_every_platform_and_the_queues() -> None:
    downloads = FakeDownloads(
        [
            PlatformStats(
                platform="instagram", total=3, succeeded=2, from_cache=1
            ),
            PlatformStats(
                platform="tiktok", total=40, succeeded=40, from_cache=0
            ),
        ]
    )

    # 2 of 3 is 66.7% and 1 of 3 is 33.3%
    assert _send("/stats", downloads) == [
        (
            -1001,
            "Статистика за 24 год:\n"
            "instagram: 3, успішних 67%, з кешу 33%\n"
            "tiktok: 40, успішних 100%, з кешу 0%\n"
            "Черга: 7\n"
            "Мертві задачі: 2",
        )
    ]


def test_stats_without_downloads_say_so() -> None:
    assert _send("/stats", FakeDownloads([])) == [
        (
            -1001,
            "Статистика за 24 год:\n"
            "завантажень не було\n"
            "Черга: 7\n"
            "Мертві задачі: 2",
        )
    ]


def test_stats_cover_the_last_24_hours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("fetchly.gateway.commands.datetime", FixedClock)
    downloads = FakeDownloads([])

    _send("/stats", downloads)

    assert downloads.since == [datetime(2026, 1, 1, 12, 30, tzinfo=UTC)]


def test_stats_are_not_shown_to_anyone_but_the_owner() -> None:
    assert _send("/stats", FakeDownloads([]), user_id=2002) == []
