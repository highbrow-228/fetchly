# Standard library imports
import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

# Third-party imports
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from structlog.testing import capture_logs

# Local imports
from fetchly.readiness import readiness_checks
from fetchly.telemetry import Metrics
from fetchly.telemetry.config import telemetry_settings
from fetchly.telemetry.server import add_telemetry_routes

type Check = Callable[[], Awaitable[object]]


async def _pass() -> None:
    return None


async def _fail() -> None:
    raise ConnectionError("redis://:redis-secret@redis refused")


async def _hang() -> None:
    await asyncio.sleep(60)


def _get(path: str, checks: dict[str, Check]) -> tuple[int, str, Any]:
    """Status, text and content type of the answer."""

    async def request() -> tuple[int, str, Any]:
        app = web.Application()
        add_telemetry_routes(app, Metrics(), _pass, checks)
        async with TestClient(TestServer(app)) as client:
            async with asyncio.timeout(5):
                answer = await client.get(path)

                return answer.status, await answer.text(), answer.content_type

    return asyncio.run(request())


def test_service_is_ready_when_every_check_passes() -> None:
    assert _get("/readyz", {"redis": _pass, "postgres": _pass}) == (
        200,
        '{"status": "ready"}',
        "application/json",
    )


@pytest.mark.parametrize(
    ("checks", "status", "body"),
    [
        (
            {"redis": _fail, "postgres": _pass},
            503,
            '{"detail": "not ready: redis"}',
        ),
        (
            {"redis": _fail, "postgres": _fail},
            503,
            '{"detail": "not ready: redis, postgres"}',
        ),
    ],
    ids=["one", "both"],
)
def test_only_the_failed_parts_are_named(
    checks: dict[str, Check], status: int, body: str
) -> None:
    # The whole body, so the error text with the password is not in it
    assert _get("/readyz", checks) == (status, body, "application/json")


def test_failed_check_is_logged_without_the_error_text() -> None:
    with capture_logs() as logs:
        _get("/readyz", {"redis": _fail, "postgres": _pass})

    assert logs == [
        {
            "event": "readiness_check_failed",
            "log_level": "warning",
            "part": "redis",
            "error": "ConnectionError",
        }
    ]


def test_check_that_hangs_counts_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(telemetry_settings, "readiness_timeout_seconds", 0.05)

    status, body, _ = _get("/readyz", {"redis": _pass, "postgres": _hang})

    assert (status, body) == (503, '{"detail": "not ready: postgres"}')


def test_liveness_does_not_depend_on_the_checks() -> None:
    with capture_logs() as logs:
        status, body, _ = _get("/healthz", {"redis": _fail, "postgres": _fail})

    # A check that ran would have been logged
    assert (status, body, logs) == (200, "ok", [])


class FakeRedis:
    def __init__(self, asked: list[str]) -> None:
        self._asked = asked

    async def ping(self) -> bool:
        self._asked.append("PING")

        return True


class FakeEngine:
    """Stands in for the engine and its connection."""

    def __init__(self, asked: list[str]) -> None:
        self._asked = asked

    @contextlib.asynccontextmanager
    async def connect(self) -> AsyncIterator["FakeEngine"]:
        yield self

    async def execute(self, statement: Any) -> None:
        self._asked.append(str(statement))


@pytest.mark.parametrize(
    ("name", "request_sent"), [("redis", "PING"), ("postgres", "SELECT 1")]
)
def test_each_check_asks_its_own_store(name: str, request_sent: str) -> None:
    asked: list[str] = []
    checks = readiness_checks(FakeRedis(asked), FakeEngine(asked))

    async def check() -> None:
        await checks[name]()

    asyncio.run(check())

    assert sorted(checks) == ["postgres", "redis"]
    assert asked == [request_sent]
