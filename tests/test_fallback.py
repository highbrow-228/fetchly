# Standard library imports
import asyncio
from pathlib import Path
from typing import Any, Optional

# Third-party imports
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

# Local imports
from fetchly.extractors.workspace import Workspace
from fetchly.fallback.endpoints import add_helper_routes
from fetchly.fallback.errors import HelperError
from fetchly.fallback.helper import HelperBot, HelperChain
from fetchly.fallback.login_service import HelperLoginService
from fetchly.fallback.session_store import HelperSessionStore
from fetchly.links.enums import Platform
from fetchly.queue.models import Job


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key: str) -> Optional[str]:
        return self.values.get(key)

    async def set(self, key: str, value: str) -> None:
        self.values[key] = value


def _app(tmp_path: Path, store: HelperSessionStore) -> web.Application:
    """The worker's helper routes with two bots and no Telegram behind."""
    workspace = Workspace(tmp_path / "work", tmp_path / "cookies")
    bots = [
        HelperBot(
            FakeRedis(),
            workspace,
            username=username,
            answer_timeout_seconds=90,
            download_timeout_seconds=300,
            max_bytes=50_000_000,
            max_items=40,
        )
        for username in ("uasaverbot", "instagramersbot")
    ]
    app = web.Application()
    add_helper_routes(
        app,
        HelperLoginService(store, api_id=1, api_hash="hash"),
        HelperChain(store, bots, api_id=1, api_hash="hash"),
    )

    return app


def _request(
    app: web.Application, method: str, path: str, **options: Any
) -> tuple[int, Any]:
    async def request() -> tuple[int, Any]:
        async with TestClient(TestServer(app)) as client:
            response = await client.request(method, path, **options)

            return response.status, await response.json()

    return asyncio.run(request())


def test_session_saved_by_a_login_wins_over_the_variable() -> None:
    store = HelperSessionStore(FakeRedis(), "from-variable")

    async def save_and_load() -> str:
        await store.save("from-login")

        return await store.load()

    assert asyncio.run(save_and_load()) == "from-login"


@pytest.mark.parametrize("fallback", ["from-variable", ""])
def test_session_falls_back_to_the_variable_when_redis_has_none(
    fallback: str,
) -> None:
    store = HelperSessionStore(FakeRedis(), fallback)

    assert asyncio.run(store.load()) == fallback


def test_helper_cannot_be_asked_before_an_account_logs_in() -> None:
    chain = HelperChain(
        HelperSessionStore(FakeRedis(), ""), [], api_id=1, api_hash="hash"
    )
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url="https://www.tiktok.com/@user/video/7412345678901234567",
    )

    with pytest.raises(HelperError, match="no account is logged in"):
        asyncio.run(chain.fetch(job))


@pytest.mark.parametrize(
    ("session", "logged_in"), [("", False), ("a-session", True)]
)
def test_state_tells_if_an_account_is_logged_in_and_lists_the_bots(
    tmp_path: Path, session: str, logged_in: bool
) -> None:
    app = _app(tmp_path, HelperSessionStore(FakeRedis(), session))

    assert _request(app, "GET", "/helper") == (
        200,
        {"logged_in": logged_in, "bots": ["uasaverbot", "instagramersbot"]},
    )


def test_login_without_a_phone_is_refused(tmp_path: Path) -> None:
    app = _app(tmp_path, HelperSessionStore(FakeRedis(), ""))

    status, body = _request(app, "POST", "/helper/login", json={})

    assert (status, list(body), "phone" in body["detail"]) == (
        400,
        ["detail"],
        True,
    )


def test_code_before_it_was_requested_is_refused(tmp_path: Path) -> None:
    app = _app(tmp_path, HelperSessionStore(FakeRedis(), ""))

    assert _request(
        app, "POST", "/helper/login/code", json={"code": "12345"}
    ) == (400, {"detail": "request a code first"})
