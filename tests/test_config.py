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


@pytest.mark.parametrize(
    "field",
    [
        "worker_concurrency",
        "max_album_items",
        "max_links_per_message",
        "user_rate_per_minute",
        "chat_rate_per_minute",
        "send_rate_per_chat_per_minute",
        "send_rate_global_per_second",
        "job_max_attempts",
        "telegram_retry_attempts",
        # Redis takes 0 as "block forever"
        "queue_block_seconds",
        "download_timeout_seconds",
        "helper_timeout_seconds",
        "telegram_request_timeout_seconds",
        "url_lock_ttl_seconds",
        "cache_ttl_seconds",
        "job_state_ttl_seconds",
        "maintenance_interval_seconds",
    ],
)
def test_zero_is_refused_and_one_accepted_where_zero_makes_no_sense(
    monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    with pytest.raises(ValidationError, match=field):
        _settings(monkeypatch, "INFO", **{field: 0})

    assert getattr(_settings(monkeypatch, "INFO", **{field: 1}), field) == 1


@pytest.mark.parametrize(
    "field",
    [
        "gateway_port",
        "gateway_metrics_port",
        "worker_metrics_port",
        "bot_api_port",
        "postgres_port",
        "redis_port",
    ],
)
def test_only_a_real_port_number_is_accepted(
    monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    for port in (0, 65536):
        with pytest.raises(ValidationError, match=field):
            _settings(monkeypatch, "INFO", **{field: port})

    for port in (1, 65535):
        settings = _settings(monkeypatch, "INFO", **{field: port})
        assert getattr(settings, field) == port


@pytest.mark.parametrize("heartbeat", [60, 61])
def test_heartbeat_not_below_the_claim_idle_time_is_refused(
    monkeypatch: pytest.MonkeyPatch, heartbeat: int
) -> None:
    with pytest.raises(ValidationError) as caught:
        _settings(
            monkeypatch,
            "INFO",
            job_heartbeat_seconds=heartbeat,
            job_claim_idle_seconds=60,
        )

    # The full text also has the input, where every name occurs anyway
    assert "job_heartbeat_seconds" in caught.value.errors()[0]["msg"]


def test_heartbeat_just_below_the_claim_idle_time_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(
        monkeypatch,
        "INFO",
        job_heartbeat_seconds=59,
        job_claim_idle_seconds=60,
    )

    assert settings.job_heartbeat_seconds == 59


def test_first_pause_longer_than_the_longest_one_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValidationError) as caught:
        _settings(
            monkeypatch, "INFO", pause_base_seconds=61, pause_max_seconds=60
        )

    assert "pause_base_seconds" in caught.value.errors()[0]["msg"]


def test_first_pause_equal_to_the_longest_one_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(
        monkeypatch, "INFO", pause_base_seconds=60, pause_max_seconds=60
    )

    assert settings.pause_base_seconds == 60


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


@pytest.mark.parametrize("stale", [0, 300])
def test_workdir_age_not_above_the_download_timeout_is_refused(
    monkeypatch: pytest.MonkeyPatch, stale: int
) -> None:
    with pytest.raises(ValidationError) as caught:
        _settings(
            monkeypatch,
            "INFO",
            workdir_stale_seconds=stale,
            download_timeout_seconds=300,
        )

    # Not the full text, it has the input with every name
    error = caught.value.errors()[0]
    assert "workdir_stale_seconds" in f"{error['loc']} {error['msg']}"


def test_workdir_age_just_above_the_download_timeout_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(
        monkeypatch,
        "INFO",
        workdir_stale_seconds=301,
        download_timeout_seconds=300,
    )

    assert settings.workdir_stale_seconds == 301
