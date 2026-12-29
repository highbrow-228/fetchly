# Standard library imports
import asyncio
import errno
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any, Optional

# Third-party imports
import pytest
from aiohttp import web

# Local imports
from fetchly.config import Settings
from fetchly.worker.__main__ import run


class FakeRedis:
    def __init__(self, close: Callable[..., Awaitable[None]]) -> None:
        self.aclose = close

    def register_script(self, script: str) -> None:
        return None

    async def ping(self) -> bool:
        return True

    async def xgroup_create(self, *_: Any, **__: Any) -> None:
        return None


def _run_with_taken_port(
    monkeypatch: pytest.MonkeyPatch,
    closed: list[str],
    broken_close: Optional[str] = None,
) -> None:
    """Run a worker whose telemetry port is taken, `closed` gets the names
    of what it closed, in order.
    """

    def closing(name: str) -> Callable[..., Awaitable[None]]:
        async def close(*_: Any) -> None:
            closed.append(name)
            if name == broken_close:
                raise RuntimeError("cannot close")

        return close

    async def start(app: web.Application, port: int) -> None:
        raise OSError(errno.EADDRINUSE, "port is taken")

    parts = {
        "resources.create_redis": lambda *_: FakeRedis(closing("redis")),
        "resources.create_async_engine": lambda *_, **__: SimpleNamespace(
            dispose=closing("engine")
        ),
        "resources.create_bot": lambda *_: SimpleNamespace(
            session=SimpleNamespace(close=closing("bot"))
        ),
        "fallback.chain.HelperChain.close": closing("helper"),
        "fallback.login_service.HelperLoginService.close": closing("login"),
        "worker.__main__.start_site": start,
    }
    for name, part in parts.items():
        monkeypatch.setattr(f"fetchly.{name}", part)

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
    asyncio.run(run(settings))


def test_worker_with_a_taken_port_reports_it_and_closes_all_it_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closed: list[str] = []

    with pytest.raises(OSError, match="port is taken") as raised:
        _run_with_taken_port(monkeypatch, closed)

    assert raised.value.errno == errno.EADDRINUSE
    # The reverse of the order they are opened in
    assert closed == ["login", "helper", "bot", "engine", "redis"]


@pytest.mark.parametrize(
    "broken", ["login", "helper", "bot", "engine", "redis"]
)
def test_one_failed_close_does_not_cancel_the_others(
    monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    closed: list[str] = []

    with pytest.raises((OSError, RuntimeError), match=r"taken|cannot close"):
        _run_with_taken_port(monkeypatch, closed, broken)

    assert closed == ["login", "helper", "bot", "engine", "redis"]
