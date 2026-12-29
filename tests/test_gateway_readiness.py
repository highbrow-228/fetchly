# Standard library imports
import asyncio
import contextlib
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any, Optional

# Third-party imports
import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import TelegramMethod
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

# Local imports
from fetchly.config import Settings
from fetchly.gateway.__main__ import run

_TELEMETRY_PORT = 19090
_WEBHOOK_PORT = 18080


class FakeRedis:
    def __init__(self, closed: set[str]) -> None:
        self._closed = closed

    def register_script(self, script: str) -> None:
        return None

    async def ping(self) -> bool:
        return True

    async def xgroup_create(self, *_: Any, **__: Any) -> None:
        return None

    async def xlen(self, name: str) -> int:
        return 0

    async def zcard(self, name: str) -> int:
        return 0

    async def set(self, *_: Any, **__: Any) -> None:
        # The key exists: the bot has left the cloud Bot API before
        return None

    async def aclose(self) -> None:
        self._closed.add("redis")


class FakeEngine:
    """Stands in for the engine and its connection."""

    def __init__(self, closed: set[str]) -> None:
        self._closed = closed

    @contextlib.asynccontextmanager
    async def connect(self) -> AsyncIterator["FakeEngine"]:
        yield self

    async def execute(self, statement: Any) -> None:
        return None

    async def dispose(self) -> None:
        self._closed.add("engine")


class FakeSession(BaseSession):
    """Telegram; `answer` replies to the only request, setWebhook."""

    def __init__(
        self, closed: set[str], answer: Callable[[], Awaitable[None]]
    ) -> None:
        super().__init__()
        self._closed = closed
        self._answer = answer

    async def close(self) -> None:
        self._closed.add("bot")

    async def make_request(
        self, bot: Bot, method: TelegramMethod[Any], *_: Any, **__: Any
    ) -> bool:
        assert method.__api_method__ == "setWebhook"
        await self._answer()

        return True

    async def stream_content(
        self, *_: Any, **__: Any
    ) -> AsyncGenerator[bytes, None]:
        raise AssertionError("no download is expected")
        yield b""


class Gateway:
    """Runs the gateway on free local ports instead of its own."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        answer: Callable[[], Awaitable[None]],
    ) -> None:
        self.closed: set[str] = set()
        self._telemetry: Optional[TestServer] = None
        parts = {
            "create_redis": lambda *_: FakeRedis(self.closed),
            "create_async_engine": lambda *_, **__: FakeEngine(self.closed),
            "create_bot": lambda *_: Bot(
                "123456:token", session=FakeSession(self.closed, answer)
            ),
        }
        for name, part in parts.items():
            monkeypatch.setattr(f"fetchly.resources.{name}", part)

        monkeypatch.setattr("fetchly.gateway.__main__.start_site", self._start)

    async def _start(self, app: web.Application, port: int) -> SimpleNamespace:
        server = TestServer(app)
        await server.start_server()
        name = {_TELEMETRY_PORT: "telemetry", _WEBHOOK_PORT: "webhook"}[port]
        if name == "telemetry":
            self._telemetry = server

        async def cleanup() -> None:
            self.closed.add(name)
            await server.close()

        return SimpleNamespace(cleanup=cleanup)

    async def run(self) -> None:
        await run(
            Settings(
                _env_file=None,
                bot_token="123456:token",
                telegram_api_id=12345,
                telegram_api_hash="api-hash",
                webhook_secret="webhook-secret",
                owner_id=1001,
                postgres_password="postgres-secret",
                redis_password="redis-secret",
                # An address, so nothing is looked up
                gateway_host="127.0.0.1",
                gateway_port=_WEBHOOK_PORT,
                gateway_metrics_port=_TELEMETRY_PORT,
            )
        )

    async def get(self, path: str) -> tuple[int, str]:
        assert self._telemetry is not None
        # Not closed: that would stop the server of the gateway too
        client = TestClient(self._telemetry)
        async with client.session.get(self._telemetry.make_url(path)) as reply:
            answer = reply.status, await reply.text()

        await client.session.close()

        return answer


def test_gateway_is_ready_only_after_telegram_accepted_the_webhook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> tuple[dict[str, tuple[int, str]], tuple[int, str]]:
        asked = asyncio.Event()
        accepted = asyncio.Event()

        async def answer() -> None:
            asked.set()
            await accepted.wait()

        gateway = Gateway(monkeypatch, answer)
        running = asyncio.create_task(gateway.run())

        async with asyncio.timeout(5):
            await asked.wait()
            before = {
                path: await gateway.get(path)
                for path in ("/readyz", "/healthz", "/metrics")
            }
            accepted.set()
            after = await gateway.get("/readyz")
            # The gateway needs a moment to read the answer of Telegram
            while after[0] == 503:
                after = await gateway.get("/readyz")

        running.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await running

        return before, after

    before, after = asyncio.run(scenario())

    assert before["/readyz"] == (503, '{"detail": "not ready: webhook"}')
    assert before["/healthz"] == (200, "ok")
    assert before["/metrics"][0] == 200
    assert after == (200, '{"status": "ready"}')


def test_gateway_whose_webhook_is_not_registered_stops_and_closes_all(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse() -> None:
        raise TelegramNetworkError(method=None, message="Bot API is down")

    gateway = Gateway(monkeypatch, refuse)

    async def scenario() -> None:
        # A gateway that ignores the failure would run on forever
        async with asyncio.timeout(5):
            await gateway.run()

    with pytest.raises(TelegramNetworkError, match="Bot API is down"):
        asyncio.run(scenario())

    assert gateway.closed == {
        "bot",
        "engine",
        "redis",
        "telemetry",
        "webhook",
    }
