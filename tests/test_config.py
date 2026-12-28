# Third-party imports
import pytest
from pydantic import ValidationError

# Local imports
from fetchly.config import Settings


def _settings(monkeypatch: pytest.MonkeyPatch, log_level: str) -> Settings:
    """Settings from the secrets and LOG_LEVEL alone."""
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
