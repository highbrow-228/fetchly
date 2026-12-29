# Standard library imports
import asyncio
from typing import Optional

# Third-party imports
import pytest
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)
from aiogram.methods import LogOut

# Local imports
from fetchly.gateway.bootstrap import leave_cloud_api

_TOKEN = "123456:made-up"


class FakeRedis:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}

    async def set(
        self, name: str, value: str, *, nx: bool = False
    ) -> Optional[bool]:
        if nx and name in self._values:
            return None

        self._values[name] = value

        return True

    async def delete(self, name: str) -> int:
        return 0 if self._values.pop(name, None) is None else 1


class FakeSession:
    async def close(self) -> None:
        return None


class FakeCloud:
    """The cloud Bot API; only its first answer may be an error."""

    def __init__(self, error: Optional[TelegramAPIError]) -> None:
        self._error = error
        self.session = FakeSession()
        self.log_outs = 0

    async def log_out(self) -> bool:
        self.log_outs += 1
        error, self._error = self._error, None
        if error:
            raise error

        return True


def _cloud(
    monkeypatch: pytest.MonkeyPatch, error: Optional[TelegramAPIError]
) -> FakeCloud:
    """The same cloud for every start of the gateway."""
    cloud = FakeCloud(error)
    monkeypatch.setattr("fetchly.gateway.bootstrap.Bot", lambda token: cloud)

    return cloud


@pytest.mark.parametrize(
    "error",
    [
        TelegramNetworkError(LogOut(), "timeout"),
        TelegramServerError(LogOut(), "Bad Gateway"),
        TelegramRetryAfter(LogOut(), "Too Many Requests", 5),
    ],
    ids=["network", "5xx", "429"],
)
def test_next_start_logs_out_again_when_the_cloud_gave_no_answer(
    monkeypatch: pytest.MonkeyPatch, error: TelegramAPIError
) -> None:
    cloud, redis = _cloud(monkeypatch, error), FakeRedis()

    with pytest.raises(type(error)):
        asyncio.run(leave_cloud_api(_TOKEN, redis))

    asyncio.run(leave_cloud_api(_TOKEN, redis))

    assert cloud.log_outs == 2


@pytest.mark.parametrize(
    "error",
    [
        None,
        TelegramUnauthorizedError(LogOut(), "Unauthorized"),
        TelegramBadRequest(LogOut(), "Logged out"),
    ],
    ids=["success", "unauthorized", "bad request"],
)
def test_next_start_does_not_log_out_again_when_the_cloud_answered(
    monkeypatch: pytest.MonkeyPatch, error: Optional[TelegramAPIError]
) -> None:
    cloud, redis = _cloud(monkeypatch, error), FakeRedis()

    asyncio.run(leave_cloud_api(_TOKEN, redis))
    asyncio.run(leave_cloud_api(_TOKEN, redis))

    assert cloud.log_outs == 1
