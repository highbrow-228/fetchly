# Standard library imports
import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

# Third-party imports
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from telethon.crypto import AuthKey
from telethon.errors import (
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)
from telethon.sessions import StringSession

# Local imports
from fetchly.domain.enums import Platform
from fetchly.extractors.models import MediaResult
from fetchly.extractors.workspace import Workspace
from fetchly.fallback.bot import HelperBot
from fetchly.fallback.chain import HelperChain
from fetchly.fallback.endpoints import add_helper_routes
from fetchly.fallback.errors import HelperLoggedOutError, HelperLoginError
from fetchly.fallback.login_service import HelperLoginService
from fetchly.fallback.session_store import HelperSessionStore
from fetchly.queue.models import Job


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def get(self, key: str) -> Optional[str]:
        return self.values.get(key)

    async def set(self, key: str, value: str) -> None:
        self.values[key] = value


class FakeClient:
    """Telethon's client; fails and answers as its FakeTelegram says."""

    def __init__(self, telegram: "FakeTelegram", session: Any) -> None:
        self._telegram = telegram
        self.session = session
        self.connected = False
        self.disconnected = False
        self.sign_ins: list[Optional[str]] = []

    async def connect(self) -> None:
        # Lets another task in, as real network calls do
        await asyncio.sleep(0)
        if self._telegram.connect_error is not None:
            raise self._telegram.connect_error

        self.connected = True

    async def disconnect(self) -> None:
        self.connected = False
        self.disconnected = True

    def is_connected(self) -> bool:
        return self.connected

    async def is_user_authorized(self) -> bool:
        return True

    async def send_code_request(self, phone: str) -> None:
        self._telegram.code_requested.set()
        await asyncio.sleep(self._telegram.code_delay)
        if self._telegram.code_error is not None:
            raise self._telegram.code_error

    async def sign_in(
        self,
        phone: Optional[str] = None,
        code: Optional[str] = None,
        *,
        password: Optional[str] = None,
    ) -> None:
        self.sign_ins.append(password or code)
        if self._telegram.sign_in_error is not None and password is None:
            raise self._telegram.sign_in_error

    async def get_me(self) -> Any:
        return self._telegram.account


class FakeTelegram:
    """Stands in for the TelegramClient class; keeps the clients it made."""

    def __init__(
        self,
        *,
        connect_error: Optional[Exception] = None,
        code_error: Optional[Exception] = None,
        code_delay: float = 0,
        sign_in_error: Optional[Exception] = None,
        account: Any = None,
    ) -> None:
        self.connect_error = connect_error
        self.code_error = code_error
        self.code_delay = code_delay
        self.sign_in_error = sign_in_error
        self.account = account
        self.code_requested = asyncio.Event()
        self.clients: list[FakeClient] = []

    def __call__(
        self,
        session: Any,
        api_id: int,
        api_hash: str,
        *,
        receive_updates: bool,
    ) -> FakeClient:
        client = FakeClient(self, session)
        self.clients.append(client)

        return client

    @property
    def disconnected(self) -> list[bool]:
        return [client.disconnected for client in self.clients]


class FakeLogin:
    """A login service that accepts everything and keeps what reached it."""

    def __init__(self) -> None:
        self.calls: list[tuple[Optional[str], ...]] = []

    async def logged_in(self) -> bool:
        return True

    async def send_code(self, phone: str) -> None:
        self.calls.append((phone,))

    async def confirm(self, code: str, password: Optional[str]) -> str:
        self.calls.append((code, password))

        return "helper_account"


class HeldBot:
    """A helper bot whose answers wait until the test lets them go."""

    username = "uasaverbot"

    def __init__(self) -> None:
        self.asked: asyncio.Queue[Any] = asyncio.Queue()
        self.answer = asyncio.Event()

    def supports(self, platform: Platform) -> bool:
        return True

    async def fetch(self, client: Any, job: Job) -> MediaResult:
        answer = self.answer
        self.asked.put_nowait(client)
        await answer.wait()

        return MediaResult(
            platform=job.platform,
            media_id="helper:741",
            extractor=self.username,
            items=[],
            workdir=Path("unused"),
            caption="",
        )


_ADMIN = {"Authorization": "Bearer admin-secret"}


def _job() -> Job:
    return Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url="https://www.tiktok.com/@user/video/7412345678901234567",
    )


def _session(key: bytes) -> str:
    """A well-formed session string, different for each key byte."""
    session = StringSession()
    session.set_dc(2, "127.0.0.1", 443)
    session.auth_key = AuthKey(key * 256)

    return str(session.save())


def _login_service(
    monkeypatch: pytest.MonkeyPatch,
    telegram: FakeTelegram,
    store: HelperSessionStore,
) -> HelperLoginService:
    monkeypatch.setattr("fetchly.fallback.client.TelegramClient", telegram)

    return HelperLoginService(store, api_id=1, api_hash="hash")


def _guarded_app(login: FakeLogin, admin_token: str) -> web.Application:
    chain = HelperChain(
        HelperSessionStore(FakeRedis(), ""), [], api_id=1, api_hash="hash"
    )
    app = web.Application()
    add_helper_routes(app, login, chain, admin_token=admin_token)

    return app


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
        admin_token="admin-secret",
    )

    return app


def _request(
    app: web.Application, method: str, path: str, **options: Any
) -> tuple[int, Any]:
    async def request() -> tuple[int, Any]:
        async with TestClient(TestServer(app)) as client:
            response = await client.request(method, path, **options)

            return response.status, await response.json(content_type=None)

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

    with pytest.raises(HelperLoggedOutError, match="no account is logged in"):
        asyncio.run(chain.fetch(_job()))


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

    status, body = _request(
        app, "POST", "/helper/login", json={}, headers=_ADMIN
    )

    assert (status, list(body), "phone" in body["detail"]) == (
        400,
        ["detail"],
        True,
    )


def test_code_before_it_was_requested_is_refused(tmp_path: Path) -> None:
    app = _app(tmp_path, HelperSessionStore(FakeRedis(), ""))

    assert _request(
        app,
        "POST",
        "/helper/login/code",
        json={"code": "12345"},
        headers=_ADMIN,
    ) == (400, {"detail": "request a code first"})


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/helper/login", {"phone": "+380500000000"}),
        ("/helper/login/code", {"code": "12345"}),
    ],
)
@pytest.mark.parametrize(
    ("admin_token", "headers"),
    [
        ("admin-secret", {}),
        ("admin-secret", {"Authorization": "Bearer other-secret"}),
        ("admin-secret", {"Authorization": "Bearer "}),
        ("admin-secret", {"Authorization": "Basic admin-secret"}),
        ("admin-secret", {"Authorization": "admin-secret"}),
        ("", {}),
        ("", {"Authorization": "Bearer "}),
        ("", {"Authorization": "Bearer other-secret"}),
    ],
)
def test_login_routes_refuse_a_caller_without_the_admin_token(
    path: str, body: dict[str, str], admin_token: str, headers: dict[str, str]
) -> None:
    login = FakeLogin()

    status, answer = _request(
        _guarded_app(login, admin_token),
        "POST",
        path,
        json=body,
        headers=headers,
    )

    assert (status, list(answer), login.calls) == (403, ["detail"], [])


def test_admin_token_that_is_not_utf8_is_refused_as_a_wrong_one() -> None:
    login = FakeLogin()

    async def status_line() -> bytes:
        async with TestServer(_guarded_app(login, "admin-secret")) as server:
            # aiohttp's own client cannot send such a header
            reader, writer = await asyncio.open_connection(
                server.host, server.port
            )
            writer.write(
                b"POST /helper/login HTTP/1.1\r\n"
                b"Host: worker\r\n"
                b"Authorization: Bearer \xff\r\n"
                b"Content-Length: 0\r\n\r\n"
            )
            line = await reader.readline()
            writer.close()
            await writer.wait_closed()

            return line

    assert asyncio.run(status_line()) == b"HTTP/1.1 403 Forbidden\r\n"
    assert login.calls == []


def test_state_is_open_without_the_admin_token() -> None:
    app = _guarded_app(FakeLogin(), "admin-secret")

    assert _request(app, "GET", "/helper") == (
        200,
        {"logged_in": True, "bots": []},
    )


@pytest.mark.parametrize(
    ("path", "body", "expected", "call"),
    [
        (
            "/helper/login",
            {"phone": "+380500000000"},
            (204, None),
            ("+380500000000",),
        ),
        (
            "/helper/login/code",
            {"code": "12345", "password": "two-step"},
            (200, {"account": "helper_account"}),
            ("12345", "two-step"),
        ),
    ],
)
def test_login_routes_serve_a_caller_with_the_admin_token(
    path: str,
    body: dict[str, str],
    expected: tuple[int, Any],
    call: tuple[str, ...],
) -> None:
    login = FakeLogin()
    app = _guarded_app(login, "admin-secret")

    answer = _request(app, "POST", path, json=body, headers=_ADMIN)

    assert (answer, login.calls) == (expected, [call])


def test_empty_code_is_refused_by_the_endpoint() -> None:
    login = FakeLogin()

    status, body = _request(
        _guarded_app(login, "admin-secret"),
        "POST",
        "/helper/login/code",
        json={"code": ""},
        headers=_ADMIN,
    )

    assert (status, list(body), login.calls) == (400, ["detail"], [])


def test_login_answers_400_when_telegram_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "fetchly.fallback.client.TelegramClient",
        FakeTelegram(connect_error=ConnectionError("no route")),
    )

    status, body = _request(
        _app(tmp_path, HelperSessionStore(FakeRedis(), "")),
        "POST",
        "/helper/login",
        json={"phone": "+380500000000"},
        headers=_ADMIN,
    )

    assert (status, list(body)) == (400, ["detail"])


@pytest.mark.parametrize(
    ("telegram", "code", "sign_ins"),
    [
        # Telethon would send a new code instead of failing
        (FakeTelegram(account=None), "", []),
        (FakeTelegram(account=None), "12345", ["12345"]),
        (
            FakeTelegram(sign_in_error=PhoneCodeInvalidError(None)),
            "12345",
            ["12345"],
        ),
        (
            FakeTelegram(sign_in_error=SessionPasswordNeededError(None)),
            "12345",
            ["12345"],
        ),
    ],
    ids=["empty code", "no account", "wrong code", "password needed"],
)
def test_failed_login_keeps_the_stored_session(
    monkeypatch: pytest.MonkeyPatch,
    telegram: FakeTelegram,
    code: str,
    sign_ins: list[str],
) -> None:
    store = HelperSessionStore(FakeRedis(), "")
    service = _login_service(monkeypatch, telegram, store)

    async def login() -> str:
        await store.save("working-session")
        await service.send_code("+380500000000")
        with pytest.raises(HelperLoginError):
            await service.confirm(code, None)

        return await store.load()

    assert asyncio.run(login()) == "working-session"
    assert telegram.clients[0].sign_ins == sign_ins


@pytest.mark.parametrize(
    ("username", "first_name", "name"),
    [
        ("helper_account", "Helper", "helper_account"),
        (None, "Helper", "Helper"),
        (None, None, "1002"),
    ],
)
def test_login_stores_the_session_and_names_the_account(
    monkeypatch: pytest.MonkeyPatch,
    username: Optional[str],
    first_name: Optional[str],
    name: str,
) -> None:
    telegram = FakeTelegram(
        account=SimpleNamespace(
            username=username, first_name=first_name, id=1002
        )
    )
    store = HelperSessionStore(FakeRedis(), "")
    service = _login_service(monkeypatch, telegram, store)

    async def login() -> tuple[list[bool], str, str]:
        await store.save("old-session")
        await service.send_code("+380500000000")
        kept = telegram.disconnected
        telegram.clients[0].session = SimpleNamespace(
            save=lambda: "new-session"
        )
        account = await service.confirm("12345", None)

        return kept, account, await store.load()

    assert asyncio.run(login()) == ([False], name, "new-session")
    assert telegram.disconnected == [True]


@pytest.mark.parametrize(
    "telegram",
    [
        FakeTelegram(connect_error=ConnectionError("no route")),
        FakeTelegram(code_error=TimeoutError()),
    ],
    ids=["connecting", "asking for the code"],
)
def test_client_is_disconnected_when_the_network_fails(
    monkeypatch: pytest.MonkeyPatch, telegram: FakeTelegram
) -> None:
    store = HelperSessionStore(FakeRedis(), "")
    service = _login_service(monkeypatch, telegram, store)

    with pytest.raises(HelperLoginError):
        asyncio.run(service.send_code("+380500000000"))

    assert telegram.disconnected == [True]


def test_phone_telegram_refuses_is_named_and_the_client_disconnected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telegram = FakeTelegram(code_error=PhoneNumberInvalidError(None))
    store = HelperSessionStore(FakeRedis(), "")
    service = _login_service(monkeypatch, telegram, store)

    with pytest.raises(HelperLoginError, match=r"^PhoneNumberInvalid$"):
        asyncio.run(service.send_code("+380"))

    assert telegram.disconnected == [True]


def test_client_is_disconnected_when_the_request_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telegram = FakeTelegram(code_delay=60)
    store = HelperSessionStore(FakeRedis(), "")
    service = _login_service(monkeypatch, telegram, store)

    async def cancel() -> None:
        request = asyncio.create_task(service.send_code("+380500000000"))
        async with asyncio.timeout(5):
            await telegram.code_requested.wait()
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request

    asyncio.run(cancel())

    assert telegram.disconnected == [True]


def test_no_client_is_left_after_two_logins_at_the_same_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telegram = FakeTelegram()
    store = HelperSessionStore(FakeRedis(), "")
    service = _login_service(monkeypatch, telegram, store)

    async def login_twice() -> None:
        await asyncio.gather(
            service.send_code("+380500000000"),
            service.send_code("+380500000001"),
        )
        await service.close()

    asyncio.run(login_twice())

    assert telegram.disconnected == [True, True]


def test_new_login_lets_the_running_fetches_finish_on_the_old_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telegram, bot = FakeTelegram(), HeldBot()
    monkeypatch.setattr("fetchly.fallback.client.TelegramClient", telegram)
    store = HelperSessionStore(FakeRedis(), _session(b"a"))
    chain = HelperChain(store, [bot], api_id=1, api_hash="hash")

    async def scenario() -> None:
        async with asyncio.timeout(5):
            first = asyncio.create_task(chain.fetch(_job()))
            old = await bot.asked.get()
            first_answer, bot.answer = bot.answer, asyncio.Event()
            second = asyncio.create_task(chain.fetch(_job()))
            assert await bot.asked.get() is old

            await store.save(_session(b"b"))
            bot.answer = asyncio.Event()
            third = asyncio.create_task(chain.fetch(_job()))
            new = await bot.asked.get()
            assert new.session.save() == _session(b"b")
            assert telegram.disconnected == [False, False]

            first_answer.set()
            assert (await first).media_id == "helper:741"
            assert telegram.disconnected == [False, False]

            # A fetch that fails also frees the client
            second.cancel()
            with pytest.raises(asyncio.CancelledError):
                await second
            assert telegram.disconnected == [True, False]

            bot.answer.set()
            assert (await third).media_id == "helper:741"
            assert telegram.disconnected == [True, False]

    asyncio.run(scenario())


def test_new_login_disconnects_an_idle_client_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    telegram, bot = FakeTelegram(), HeldBot()
    monkeypatch.setattr("fetchly.fallback.client.TelegramClient", telegram)
    store = HelperSessionStore(FakeRedis(), _session(b"a"))
    chain = HelperChain(store, [bot], api_id=1, api_hash="hash")

    async def scenario() -> list[bool]:
        async with asyncio.timeout(5):
            bot.answer.set()
            await chain.fetch(_job())
            await store.save(_session(b"b"))

            bot.answer = asyncio.Event()
            running = asyncio.create_task(chain.fetch(_job()))
            await bot.asked.get()
            await bot.asked.get()
            during_the_next_fetch = telegram.disconnected
            bot.answer.set()
            await running

            return during_the_next_fetch

    assert asyncio.run(scenario()) == [True, False]
