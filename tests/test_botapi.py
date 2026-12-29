# Standard library imports
import asyncio
from typing import Any

# Third-party imports
import pytest
from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.methods import GetMe

# Local imports
from fetchly.botapi import RetryAfterMiddleware, create_bot
from fetchly.config import Settings


def _too_many_requests(seconds: int) -> TelegramRetryAfter:
    return TelegramRetryAfter(GetMe(), "Too Many Requests", seconds)


class FakeTelegram:
    """Raises the errors one by one, then answers."""

    def __init__(self, errors: list[TelegramAPIError]) -> None:
        self._errors = errors
        self.requests = 0

    async def __call__(self, *_: Any, **__: Any) -> str:
        self.requests += 1
        if self._errors:
            raise self._errors.pop(0)

        return "answer"


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Seconds of every pause; none of them really happens."""
    seconds: list[float] = []

    async def sleep(delay: float) -> None:
        seconds.append(delay)

    monkeypatch.setattr("fetchly.botapi.asyncio.sleep", sleep)

    return seconds


def _request(telegram: FakeTelegram, attempts: int) -> Any:
    middleware = RetryAfterMiddleware(attempts)

    return asyncio.run(middleware(telegram, Bot("123456:token"), GetMe()))


def _settings(monkeypatch: pytest.MonkeyPatch, **values: Any) -> Settings:
    """Settings from the given values alone."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)

    return Settings(
        _env_file=None,
        bot_token="123456:token",
        telegram_api_id=12345,
        telegram_api_hash="api-hash",
        webhook_secret="webhook-secret",
        owner_id=1001,
        postgres_password="postgres-secret",
        redis_password="redis-secret",
        **values,
    )


def test_request_is_repeated_after_the_wait_telegram_asked_for(
    pauses: list[float],
) -> None:
    telegram = FakeTelegram([_too_many_requests(5), _too_many_requests(7)])

    assert _request(telegram, attempts=3) == "answer"
    assert pauses == [5, 7]


@pytest.mark.parametrize(
    ("attempts", "waited"), [(1, []), (3, [5, 5])], ids=["one", "three"]
)
def test_last_attempt_passes_the_429_on_without_a_wait(
    pauses: list[float], attempts: int, waited: list[float]
) -> None:
    telegram = FakeTelegram([_too_many_requests(5) for _ in range(10)])

    with pytest.raises(TelegramRetryAfter):
        _request(telegram, attempts=attempts)

    assert telegram.requests == attempts
    assert pauses == waited


def test_other_error_is_not_repeated(pauses: list[float]) -> None:
    telegram = FakeTelegram([TelegramNetworkError(GetMe(), "timeout")])

    with pytest.raises(TelegramNetworkError):
        _request(telegram, attempts=3)

    assert telegram.requests == 1
    assert pauses == []


def test_bot_talks_to_the_local_server_with_the_configured_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(
        monkeypatch,
        bot_api_host="local-api",
        bot_api_port=18099,
        telegram_request_timeout_seconds=42,
    )

    session = create_bot(settings).session

    assert session.api.api_url("123456:token", "getMe") == (
        "http://local-api:18099/bot123456:token/getMe"
    )
    # Files go to a local server as paths, not as uploads
    assert session.api.is_local is True
    assert session.timeout == 42


def test_bot_tries_as_many_times_as_configured(
    monkeypatch: pytest.MonkeyPatch, pauses: list[float]
) -> None:
    bot = create_bot(_settings(monkeypatch, telegram_retry_attempts=2))
    telegram = FakeTelegram([_too_many_requests(5) for _ in range(10)])
    monkeypatch.setattr(bot.session, "make_request", telegram)

    with pytest.raises(TelegramRetryAfter):
        asyncio.run(bot(GetMe()))

    assert telegram.requests == 2
