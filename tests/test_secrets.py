# Standard library imports
import asyncio
from pathlib import Path
from typing import Any, Optional

# Third-party imports
import pytest
from pydantic import ValidationError
from telethon.crypto import AuthKey
from telethon.sessions import StringSession

# Local imports
from fetchly.botapi import create_bot
from fetchly.config import Settings
from fetchly.domain.enums import Platform
from fetchly.extractors.errors import ExtractionError
from fetchly.extractors.gallerydl import GalleryDlExtractor
from fetchly.extractors.models import ExtractorOptions, ProcessOutput
from fetchly.extractors.workspace import Workspace
from fetchly.extractors.ytdlp import YtDlpExtractor
from fetchly.fallback.errors import HelperError
from fetchly.fallback.helper import build_helper
from fetchly.fallback.session_store import HelperSessionStore
from fetchly.queue.models import Job
from fetchly.redis_client import create_redis

_VIDEO_POST = "https://www.tiktok.com/@user/video/7412345678901234567"
_PROXY = "http://user:proxy-pass@host:1080"


class FakeRedis:
    async def get(self, key: str) -> Optional[str]:
        return None


def _settings(monkeypatch: pytest.MonkeyPatch, **values: Any) -> Settings:
    """Settings from the given values alone, whatever the environment has."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)

    given: dict[str, Any] = {
        "bot_token": "123456:bot-token",
        "telegram_api_id": 12345,
        "telegram_api_hash": "api-hash",
        "webhook_secret": "webhook-secret",
        "owner_id": 1001,
        "postgres_password": "postgres-pass",
        "redis_password": "redis-pass",
    }

    return Settings(_env_file=None, **(given | values))


def _options(settings: Settings) -> ExtractorOptions:
    return ExtractorOptions(
        timeout_seconds=30,
        max_bytes=50_000_000,
        max_duration_seconds=900,
        max_height=1080,
        max_items=10,
        proxies=settings.proxies,
    )


def _tool_command(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    extractor: type[YtDlpExtractor] | type[GalleryDlExtractor],
    settings: Settings,
) -> list[str]:
    """The command the tool is started with; the run itself fails."""
    commands: list[list[str]] = []

    async def run_process(
        command: list[str], timeout_seconds: float, tool: str = ""
    ) -> ProcessOutput:
        commands.append(command)

        return ProcessOutput(
            returncode=1, stdout="", stderr="error: connection reset by peer"
        )

    monkeypatch.setattr(f"{extractor.__module__}.run_process", run_process)
    workspace = Workspace(tmp_path / "work", tmp_path / "cookies")

    with pytest.raises(ExtractionError):
        asyncio.run(
            extractor(_options(settings), workspace).extract(_VIDEO_POST)
        )

    (command,) = commands

    return command


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("bot_token", "123456:hidden-value"),
        ("telegram_api_hash", "hidden-value"),
        ("webhook_secret", "hidden-value"),
        ("admin_token", "hidden-value"),
        ("postgres_password", "hidden-value"),
        ("redis_password", "hidden-value"),
        ("helper_session", "hidden-value"),
        ("proxy_tiktok", "http://user:hidden-value@host:1080"),
        ("proxy_instagram", "http://user:hidden-value@host:1080"),
        ("proxy_youtube", "http://user:hidden-value@host:1080"),
        ("proxy_twitter", "http://user:hidden-value@host:1080"),
        ("proxy_reddit", "http://user:hidden-value@host:1080"),
        ("proxy_facebook", "http://user:hidden-value@host:1080"),
    ],
)
def test_printed_settings_do_not_show_the_secret(
    monkeypatch: pytest.MonkeyPatch, field: str, value: str
) -> None:
    settings = _settings(monkeypatch, **{field: value})

    # The value was taken, so there is something to hide
    assert getattr(settings, field).get_secret_value() == value
    assert "hidden-value" not in repr(settings)
    assert "hidden-value" not in str(settings)


def test_refused_settings_do_not_show_a_secret_in_the_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValidationError) as caught:
        _settings(
            monkeypatch,
            job_heartbeat_seconds=60,
            job_claim_idle_seconds=60,
            proxy_facebook=_PROXY,
        )

    assert "proxy-pass" not in str(caught.value)


def test_printed_extractor_options_do_not_show_the_proxy_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    options = _options(_settings(monkeypatch, proxy_tiktok=_PROXY))

    assert options.proxies[Platform.TIKTOK].get_secret_value() == _PROXY
    assert "proxy-pass" not in repr(options)


def test_postgres_url_has_the_real_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = _settings(
        monkeypatch, postgres_host="db", postgres_port=5432
    ).postgres_url

    assert url.render_as_string(hide_password=False) == (
        "postgresql+asyncpg://fetchly:postgres-pass@db:5432/fetchly"
    )


def test_redis_client_gets_the_real_password_host_and_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = create_redis(
        _settings(monkeypatch, redis_host="cache", redis_port=6380)
    )

    given = redis.connection_pool.connection_kwargs
    assert (given["host"], given["port"], given["password"]) == (
        "cache",
        6380,
        "redis-pass",
    )


def test_bot_gets_the_real_token(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(monkeypatch)

    async def token() -> str:
        bot = create_bot(settings)
        await bot.session.close()

        return bot.token

    assert asyncio.run(token()) == "123456:bot-token"


@pytest.mark.parametrize("extractor", [YtDlpExtractor, GalleryDlExtractor])
def test_tool_gets_the_real_proxy_of_the_platform(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    extractor: type[YtDlpExtractor] | type[GalleryDlExtractor],
) -> None:
    settings = _settings(monkeypatch, proxy_tiktok=_PROXY)

    command = _tool_command(monkeypatch, tmp_path, extractor, settings)

    assert command[command.index("--proxy") + 1] == (
        "http://user:proxy-pass@host:1080"
    )


@pytest.mark.parametrize("extractor", [YtDlpExtractor, GalleryDlExtractor])
def test_tool_gets_no_proxy_when_the_platform_has_none(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    extractor: type[YtDlpExtractor] | type[GalleryDlExtractor],
) -> None:
    settings = _settings(monkeypatch, proxy_tiktok="", proxy_instagram=_PROXY)

    command = _tool_command(monkeypatch, tmp_path, extractor, settings)

    assert command[-1] == _VIDEO_POST
    assert "--proxy" not in command


def test_helper_logs_in_to_telegram_with_the_real_api_hash(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    given: list[tuple[int, str]] = []

    class LoggedOutClient:
        def __init__(
            self,
            session: StringSession,
            api_id: int,
            api_hash: str,
            *,
            receive_updates: bool,
        ) -> None:
            given.append((api_id, api_hash))

        def is_connected(self) -> bool:
            return True

        async def is_user_authorized(self) -> bool:
            return False

    monkeypatch.setattr(
        "fetchly.fallback.helper.TelegramClient", LoggedOutClient
    )
    session = StringSession()
    session.set_dc(2, "127.0.0.1", 443)
    session.auth_key = AuthKey(b"a" * 256)
    redis: Any = FakeRedis()
    helper = build_helper(
        _settings(monkeypatch),
        redis,
        Workspace(tmp_path / "work", tmp_path / "cookies"),
        HelperSessionStore(redis, session.save()),
    )
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url=_VIDEO_POST,
    )

    with pytest.raises(HelperError, match="session is not authorized"):
        asyncio.run(helper.fetch(job))

    assert given == [(12345, "api-hash")]
