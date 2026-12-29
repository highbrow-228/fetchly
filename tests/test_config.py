# Standard library imports
from typing import Any

# Third-party imports
import pytest
from pydantic import ValidationError
from pydantic_settings import BaseSettings

# Local imports
from fetchly.config import Settings
from fetchly.extractors.config import ExtractorsSettings
from fetchly.ratelimit.config import RatelimitSettings
from fetchly.telemetry.config import TelemetrySettings
from fetchly.worker.config import WorkerSettings


def _settings(
    monkeypatch: pytest.MonkeyPatch, log_level: str, **values: Any
) -> Settings:
    """Settings from the secrets, LOG_LEVEL and the given values alone."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)

    monkeypatch.setenv("LOG_LEVEL", log_level)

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


@pytest.mark.parametrize(
    ("given", "level"),
    [
        ("CRITICAL", "CRITICAL"),
        ("NOTSET", "NOTSET"),
        ("critical", "CRITICAL"),
        ("Debug", "DEBUG"),
        ("WARN", "WARNING"),
        ("warn", "WARNING"),
        ("FATAL", "CRITICAL"),
    ],
)
def test_log_level_takes_the_names_the_logging_module_takes(
    monkeypatch: pytest.MonkeyPatch, given: str, level: str
) -> None:
    assert _settings(monkeypatch, given).log_level == level


def test_unknown_log_level_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValidationError, match="log_level"):
        _settings(monkeypatch, "VERBOSE")


@pytest.mark.parametrize(
    ("settings", "field", "value"),
    [
        (RatelimitSettings, "intake_window_seconds", 0),
        (RatelimitSettings, "intake_window_seconds", -1),
        (RatelimitSettings, "send_chat_window_seconds", 0),
        (RatelimitSettings, "send_chat_window_seconds", -1),
        (RatelimitSettings, "send_global_window_seconds", 0),
        (RatelimitSettings, "send_global_window_seconds", -1),
        (WorkerSettings, "retry_delays_seconds", ()),
        (WorkerSettings, "retry_delays_seconds", (-1,)),
        (WorkerSettings, "telegram_album_size", 0),
        (WorkerSettings, "telegram_album_size", 11),
        # Every directory starts with an empty prefix
        (ExtractorsSettings, "workdir_prefix", ""),
    ],
)
def test_value_that_would_break_jobs_is_refused_at_start(
    settings: type[BaseSettings], field: str, value: object
) -> None:
    with pytest.raises(ValidationError, match=field):
        settings(**{field: value})


@pytest.mark.parametrize(
    ("settings", "field", "value"),
    [
        (RatelimitSettings, "intake_window_seconds", 1),
        (RatelimitSettings, "send_chat_window_seconds", 1),
        (RatelimitSettings, "send_global_window_seconds", 1),
        # A retry without a delay
        (WorkerSettings, "retry_delays_seconds", (0,)),
        (WorkerSettings, "telegram_album_size", 1),
        (WorkerSettings, "telegram_album_size", 10),
    ],
)
def test_value_on_the_bound_is_accepted(
    settings: type[BaseSettings], field: str, value: object
) -> None:
    assert getattr(settings(**{field: value}), field) == value


def test_events_page_above_the_maximum_is_refused() -> None:
    with pytest.raises(ValidationError, match="events_page_size"):
        TelemetrySettings(events_page_size=101, events_max_page_size=100)


def test_events_page_equal_to_the_maximum_is_accepted() -> None:
    settings = TelemetrySettings(
        events_page_size=100, events_max_page_size=100
    )

    assert settings.events_page_size == 100


def test_webhook_path_without_a_leading_slash_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValidationError, match="webhook_path"):
        _settings(monkeypatch, "INFO", webhook_path="hook")
