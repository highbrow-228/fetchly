# Standard library imports
import asyncio
from collections.abc import AsyncGenerator
from typing import Any

# Third-party imports
import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.types import Message, Update
from aiohttp.test_utils import TestClient, TestServer
from structlog.testing import capture_logs

# Local imports
from fetchly.gateway.app import build_webhook_app
from fetchly.gateway.in_flight import InFlightUpdates

_UPDATE = {
    "update_id": 1,
    "message": {
        "message_id": 7,
        "date": 1767323045,
        "chat": {"id": -1001, "type": "supergroup"},
        "text": "hello",
    },
}


class FakeSession(BaseSession):
    """Session of the bot; notes when it is closed."""

    def __init__(self, steps: list[str]) -> None:
        super().__init__()
        self._steps = steps

    async def close(self) -> None:
        self._steps.append("session closed")

    async def make_request(self, *_: Any, **__: Any) -> Any:
        raise AssertionError("no request is expected")

    async def stream_content(
        self, *_: Any, **__: Any
    ) -> AsyncGenerator[bytes, None]:
        raise AssertionError("no download is expected")
        yield b""


def _stop_during_an_update(
    *, handler_seconds: float, wait_seconds: float
) -> list[str]:
    """What happened, in order, when the app stopped amid an update."""
    steps: list[str] = []

    async def scenario() -> None:
        started = asyncio.Event()
        dispatcher = Dispatcher()

        async def handle(message: Message) -> None:
            started.set()
            await asyncio.sleep(handler_seconds)
            steps.append("update handled")

        dispatcher.message.register(handle)
        app = build_webhook_app(
            dispatcher,
            Bot("123456:token", session=FakeSession(steps)),
            secret="webhook-secret",
            path="/webhook",
            shutdown_wait_seconds=wait_seconds,
        )
        client = TestClient(TestServer(app))
        await client.start_server()
        answer = await client.post(
            "/webhook",
            json=_UPDATE,
            headers={"X-Telegram-Bot-Api-Secret-Token": "webhook-secret"},
        )
        assert answer.status == 200

        async with asyncio.timeout(5):
            await started.wait()
            await client.close()

    asyncio.run(scenario())

    return steps


def test_update_in_progress_is_handled_before_the_bot_is_closed() -> None:
    steps = _stop_during_an_update(handler_seconds=0.1, wait_seconds=5)

    assert steps == ["update handled", "session closed"]


def test_update_longer_than_the_wait_is_abandoned_and_logged() -> None:
    with capture_logs() as logs:
        steps = _stop_during_an_update(handler_seconds=60, wait_seconds=0.05)

    assert steps == ["session closed"]
    assert logs == [
        {"event": "updates_abandoned", "log_level": "warning", "updates": 1}
    ]


def test_wait_lasts_until_the_last_of_the_updates_is_handled() -> None:
    async def scenario() -> tuple[bool, bool]:
        in_flight = InFlightUpdates()
        slow = asyncio.Event()

        async def quick_handler(*_: Any) -> None:
            return None

        async def slow_handler(*_: Any) -> None:
            await slow.wait()

        update = Update(update_id=1)
        task = asyncio.create_task(in_flight(slow_handler, update, {}))
        await asyncio.sleep(0)
        await in_flight(quick_handler, update, {})
        before = await in_flight.wait(0.02)
        slow.set()
        after = await in_flight.wait(5)
        await task

        return before, after

    assert asyncio.run(scenario()) == (False, True)


def test_failed_update_does_not_hold_the_shutdown() -> None:
    async def scenario() -> bool:
        in_flight = InFlightUpdates()

        async def crash(*_: Any) -> None:
            raise RuntimeError("unexpected")

        with pytest.raises(RuntimeError, match="unexpected"):
            await in_flight(crash, Update(update_id=1), {})

        return await in_flight.wait(0.02)

    assert asyncio.run(scenario()) is True
