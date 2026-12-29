# Standard library imports
import asyncio
from collections import Counter
from typing import Optional

# Third-party imports
import pytest

# Local imports
from fetchly.ratelimit import IntakeLimiter, SendLimiter
from fetchly.ratelimit.config import RatelimitSettings
from fetchly.ratelimit.window import per_window


class Clock:
    """Stands in for `time` and `asyncio`; a sleep moves the time at once."""

    def __init__(self) -> None:
        # The start of a window of any length used here
        self.now = 1_200_000_000.0
        self.waits: list[float] = []

    def time(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        if len(self.waits) > 5:
            raise AssertionError("the batch is never let through")

        self.now += seconds


class FakePipeline:
    def __init__(self, counts: Counter[str]) -> None:
        self._counts = counts
        self._results: list[int] = []

    async def __aenter__(self) -> "FakePipeline":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def incr(self, key: str) -> None:
        self.incrby(key, 1)

    def incrby(self, key: str, amount: int) -> None:
        self._counts[key] += amount
        self._results.append(self._counts[key])

    def expire(self, key: str, seconds: int) -> None:
        self._results.append(1)

    async def execute(self) -> list[int]:
        return self._results


class FakeRedis:
    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()

    def pipeline(self, transaction: bool) -> FakePipeline:
        return FakePipeline(self.counts)

    async def decrby(self, key: str, amount: int) -> None:
        self.counts[key] -= amount


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr("fetchly.ratelimit.intake.time", clock)
    monkeypatch.setattr("fetchly.ratelimit.send.time", clock)
    monkeypatch.setattr("fetchly.ratelimit.send.asyncio", clock)

    return clock


def _use(monkeypatch: pytest.MonkeyPatch, settings: RatelimitSettings) -> None:
    for module in ("intake", "send"):
        monkeypatch.setattr(
            f"fetchly.ratelimit.{module}.ratelimit_settings", settings
        )


def _acquire(limiter: SendLimiter, batches: list[tuple[int, int]]) -> None:
    """Send batches one after another, as (chat id, messages) pairs."""

    async def acquire_all() -> None:
        for chat_id, messages in batches:
            await limiter.acquire(chat_id, messages)

    asyncio.run(acquire_all())


@pytest.mark.parametrize(
    ("rate", "window", "unit", "expected"),
    [
        (5, 30, 60, 2),
        (5, 60, 60, 5),
        (5, 120, 60, 10),
        (25, 2, 1, 50),
        # Half an event, but a window never blocks everything
        (1, 30, 60, 1),
    ],
)
def test_limit_of_a_window_keeps_the_declared_rate(
    rate: int, window: int, unit: int, expected: int
) -> None:
    assert per_window(rate, window, unit_seconds=unit) == expected


@pytest.mark.parametrize(
    ("user_limit", "chat_limit", "scope"),
    [(4, 100, "user"), (100, 4, "chat")],
)
def test_third_link_in_half_a_minute_is_over_four_per_minute(
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    user_limit: int,
    chat_limit: int,
    scope: str,
) -> None:
    _use(monkeypatch, RatelimitSettings(intake_window_seconds=30))
    limiter = IntakeLimiter(FakeRedis(), user_limit, chat_limit)

    async def three_links() -> list[Optional[str]]:
        return [await limiter.exceeded(1002, -1001) for _ in range(3)]

    assert asyncio.run(three_links()) == [None, None, scope]


def test_chat_limit_per_minute_is_scaled_to_the_send_window(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    _use(monkeypatch, RatelimitSettings(send_chat_window_seconds=30))
    limiter = SendLimiter(FakeRedis(), 4, 100)

    _acquire(limiter, [(-1001, 1), (-1001, 1)])
    assert clock.waits == []

    _acquire(limiter, [(-1001, 1)])
    assert clock.waits == [30]


def test_global_limit_per_second_is_scaled_to_the_send_window(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    _use(monkeypatch, RatelimitSettings(send_global_window_seconds=2))
    limiter = SendLimiter(FakeRedis(), 1000, 25)

    # 50 messages to different chats fill the window
    _acquire(limiter, [(-1001, 25), (-1002, 25)])
    assert clock.waits == []

    _acquire(limiter, [(-1003, 1)])
    assert clock.waits == [2]


@pytest.mark.parametrize(
    ("batches", "waits"),
    [
        # Alone in an empty window
        ([10], []),
        # The window is used, so the album takes the next one
        ([1, 10], [30]),
        # Nothing else fits next to the album
        ([10, 1], [30]),
        # A batch that fits is held back by a used window as before
        ([2, 2], [30]),
    ],
)
def test_album_over_the_limit_goes_alone_in_an_empty_window(
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    batches: list[int],
    waits: list[float],
) -> None:
    _use(monkeypatch, RatelimitSettings(send_chat_window_seconds=30))
    # 6 per minute is 3 per window
    limiter = SendLimiter(FakeRedis(), 6, 100)

    _acquire(limiter, [(-1001, messages) for messages in batches])

    assert clock.waits == waits
