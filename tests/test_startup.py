# Standard library imports
import asyncio
import errno
import socket
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any, Optional

# Third-party imports
import pytest
from aiohttp import web

# Local imports
from fetchly.config import Settings
from fetchly.gateway.__main__ import run
from fetchly.telemetry.server import start_site


def test_taken_port_is_reported_and_the_app_is_cleaned_up() -> None:
    cleaned: list[str] = []

    async def clean(_: web.Application) -> None:
        cleaned.append("app")

    app = web.Application()
    app.on_cleanup.append(clean)

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        with pytest.raises(OSError) as raised:
            asyncio.run(start_site(app, taken.getsockname()[1]))

    assert raised.value.errno == errno.EADDRINUSE
    assert cleaned == ["app"]


class FakeRedis:
    def __init__(self, close: Callable[[], Awaitable[None]]) -> None:
        self.aclose = close

    def register_script(self, script: str) -> None:
        return None

    async def ping(self) -> bool:
        return True

    async def xgroup_create(self, *_: Any, **__: Any) -> None:
        return None


def _fail_to_start(
    monkeypatch: pytest.MonkeyPatch, broken_close: Optional[str] = None
) -> list[str]:
    """What was closed after the webhook port turned out to be taken."""
    closed: list[str] = []
    sites: list[int] = []

    def closing(name: str) -> Callable[[], Awaitable[None]]:
        async def close() -> None:
            closed.append(name)
            if name == broken_close:
                raise RuntimeError("cannot close")

        return close

    async def start(app: web.Application, port: int) -> SimpleNamespace:
        sites.append(port)
        # The telemetry port is free, the webhook port is not
        if len(sites) == 2:
            raise OSError(errno.EADDRINUSE, "port is taken")

        return SimpleNamespace(cleanup=closing("telemetry"))

    parts = {
        "create_redis": lambda *_: FakeRedis(closing("redis")),
        "create_async_engine": lambda *_, **__: SimpleNamespace(
            dispose=closing("engine")
        ),
        "create_bot": lambda *_: SimpleNamespace(
            session=SimpleNamespace(close=closing("bot"))
        ),
    }
    for name, part in parts.items():
        monkeypatch.setattr(f"fetchly.resources.{name}", part)

    monkeypatch.setattr("fetchly.gateway.__main__.start_site", start)

    settings = Settings(
        _env_file=None,
        bot_token="123456:token",
        telegram_api_id=12345,
        telegram_api_hash="api-hash",
        webhook_secret="webhook-secret",
        owner_id=1001,
        postgres_password="postgres-secret",
        redis_password="redis-secret",
    )
    with pytest.raises((OSError, RuntimeError), match=r"taken|cannot close"):
        asyncio.run(run(settings))

    return sorted(closed)


def test_gateway_that_fails_to_start_closes_all_it_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _fail_to_start(monkeypatch) == [
        "bot",
        "engine",
        "redis",
        "telemetry",
    ]


@pytest.mark.parametrize("broken", ["telemetry", "bot", "engine", "redis"])
def test_one_failed_close_does_not_cancel_the_others(
    monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    assert _fail_to_start(monkeypatch, broken) == [
        "bot",
        "engine",
        "redis",
        "telemetry",
    ]
