# Standard library imports
import asyncio
import json
from datetime import UTC, datetime
from typing import Any, Optional

# Third-party imports
import pytest
from aiogram.types import Chat, Message, PhotoSize

# Local imports
from fetchly.extractors.enums import MediaKind
from fetchly.links.enums import Platform
from fetchly.queue.models import Job
from fetchly.worker.config import WorkerSettings
from fetchly.worker.models import Outgoing
from fetchly.worker.sender import MediaSender

_JOB = Job(
    chat_id=-1001,
    chat_type="supergroup",
    message_id=7,
    platform=Platform.TIKTOK,
    url="https://www.tiktok.com/@user/photo/7412345678901234567",
)


class FakeBot:
    """Keeps the albums that reached the chat, as (media, caption) pairs."""

    def __init__(self, failing_call: Optional[int] = None) -> None:
        # Number of the send_media_group call Telegram refuses, from 1
        self.failing_call = failing_call
        self._calls = 0
        self.albums: list[list[tuple[str, Optional[str]]]] = []

    async def send_media_group(
        self, chat_id: int, media: list[Any], **options: Any
    ) -> list[Message]:
        self._calls += 1
        if self._calls == self.failing_call:
            raise ConnectionError("telegram is unreachable")

        self.albums.append([(item.media, item.caption) for item in media])

        return [
            Message(
                message_id=1,
                date=datetime(2026, 1, 1, tzinfo=UTC),
                chat=Chat(id=chat_id, type="supergroup"),
                photo=[
                    PhotoSize(
                        file_id=f"id-of-{item.media}",
                        file_unique_id="unique",
                        width=720,
                        height=1280,
                    )
                ],
            )
            for item in media
        ]

    def media(self) -> list[str]:
        return [media for album in self.albums for media, _ in album]

    def captions(self) -> list[Optional[str]]:
        return [caption for album in self.albums for _, caption in album]


class NoLimit:
    async def acquire(self, chat_id: int, messages: int) -> None:
        return None


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key: str) -> Optional[str]:
        return self.values.get(key)

    async def set(self, key: str, value: str, ex: Optional[int]) -> None:
        self.values[key] = value

    async def delete(self, key: str) -> None:
        self.values.pop(key, None)


def _photos(count: int) -> list[Outgoing]:
    return [
        Outgoing(kind=MediaKind.PHOTO, media=f"photo-{number:02}")
        for number in range(1, count + 1)
    ]


def _names(prefix: str, first: int, last: int) -> list[str]:
    return [f"{prefix}{number:02}" for number in range(first, last + 1)]


def _send(
    bot: FakeBot, redis: FakeRedis, count: int, caption: str
) -> list[str]:
    """Send a post of `count` photos; returns the stored file ids."""
    sender = MediaSender(bot, NoLimit(), redis, progress_ttl_seconds=3600)
    sent = asyncio.run(sender.send(_JOB, _photos(count), caption))

    return [item.file_id for item in sent]


def test_long_post_goes_out_as_albums_of_ten_with_one_caption() -> None:
    bot, redis = FakeBot(), FakeRedis()

    file_ids = _send(bot, redis, 25, "caption")

    assert [len(album) for album in bot.albums] == [10, 10, 5]
    assert bot.captions() == ["caption"] + [None] * 24
    assert file_ids == _names("id-of-photo-", 1, 25)
    assert redis.values == {}


def test_retry_after_a_failed_album_sends_only_the_rest() -> None:
    bot, redis = FakeBot(failing_call=2), FakeRedis()

    with pytest.raises(ConnectionError):
        _send(bot, redis, 25, "caption")

    delivered_first = bot.media()
    file_ids = _send(bot, redis, 25, "caption")

    assert delivered_first == _names("photo-", 1, 10)
    # Nothing twice, and the caption only with the first album
    assert bot.media() == _names("photo-", 1, 25)
    assert bot.captions() == ["caption"] + [None] * 24
    assert file_ids == _names("id-of-photo-", 1, 25)
    assert redis.values == {}


@pytest.mark.parametrize(
    ("stored", "post"),
    [
        # Not whole albums
        (5, 25),
        # Not fewer than the post has
        (20, 20),
        (30, 25),
        # Whole albums, but a bare list is the format of an older version
        (10, 25),
    ],
)
def test_stored_progress_that_does_not_fit_the_post_is_ignored(
    stored: int, post: int
) -> None:
    bot, redis = FakeBot(failing_call=2), FakeRedis()

    with pytest.raises(ConnectionError):
        _send(bot, redis, 25, "caption")

    # The failed attempt left its progress under the key of the job
    (key,) = redis.values
    redis.values[key] = json.dumps(
        [
            {"kind": "photo", "file_id": name}
            for name in _names("old-", 1, stored)
        ]
    )
    bot.albums.clear()

    file_ids = _send(bot, redis, post, "caption")

    assert bot.media() == _names("photo-", 1, post)
    assert bot.captions()[0] == "caption"
    assert file_ids == _names("id-of-photo-", 1, post)


def _use_album_size(monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    monkeypatch.setattr(
        "fetchly.worker.sender.worker_settings",
        WorkerSettings(telegram_album_size=size),
    )


@pytest.mark.parametrize(
    ("new_size", "albums"),
    [(4, [10, 4, 4, 4, 2]), (3, [10, 3, 3, 3, 3, 2])],
)
def test_retry_with_another_album_size_sends_only_the_rest(
    monkeypatch: pytest.MonkeyPatch, new_size: int, albums: list[int]
) -> None:
    bot, redis = FakeBot(failing_call=2), FakeRedis()

    _use_album_size(monkeypatch, 10)
    with pytest.raises(ConnectionError):
        _send(bot, redis, 24, "caption")

    _use_album_size(monkeypatch, new_size)
    file_ids = _send(bot, redis, 24, "caption")

    assert [len(album) for album in bot.albums] == albums
    assert bot.media() == _names("photo-", 1, 24)
    assert file_ids == _names("id-of-photo-", 1, 24)


def test_post_with_another_number_of_files_is_sent_from_the_start() -> None:
    bot, redis = FakeBot(failing_call=2), FakeRedis()

    with pytest.raises(ConnectionError):
        _send(bot, redis, 25, "caption")

    bot.albums.clear()
    file_ids = _send(bot, redis, 24, "caption")

    assert bot.media() == _names("photo-", 1, 24)
    assert bot.captions() == ["caption"] + [None] * 23
    assert file_ids == _names("id-of-photo-", 1, 24)


def test_progress_is_stored_with_the_number_of_files_in_the_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_album_size(monkeypatch, 2)
    bot, redis = FakeBot(failing_call=2), FakeRedis()

    with pytest.raises(ConnectionError):
        _send(bot, redis, 4, "caption")

    (stored,) = redis.values.values()
    progress = json.loads(stored)
    # The next version of the worker reads it after a deploy
    assert progress["total"] == 4
    assert progress["items"] == [
        {"kind": "photo", "file_id": "id-of-photo-01"},
        {"kind": "photo", "file_id": "id-of-photo-02"},
    ]
