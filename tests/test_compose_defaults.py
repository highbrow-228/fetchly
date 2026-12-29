# Standard library imports
import re
from pathlib import Path

# Third-party imports
import pytest

# Local imports
from fetchly.config import Settings

_COMPOSE = Path(__file__).resolve().parents[1] / "docker-compose.yml"
# ${NAME:-default}
_WITH_DEFAULT = re.compile(r"\$\{([A-Z0-9_]+):-([^}]*)\}")


def _settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Settings from the secrets alone, whatever the environment has."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)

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


def test_settings_load_with_only_the_secrets_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch)

    assert (
        settings.owner_id,
        settings.redis_password.get_secret_value(),
    ) == (
        1001,
        "redis-secret",
    )


def test_compose_repeats_the_defaults_of_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(monkeypatch)
    repeated = {
        (name, default)
        for name, default in _WITH_DEFAULT.findall(_COMPOSE.read_text())
        if name.lower() in Settings.model_fields
    }

    names = {name for name, _ in repeated}
    # The file does repeat settings, so the comparison below is not empty
    assert {"POSTGRES_PORT", "REDIS_PORT", "SHARED_DIR"} <= names
    assert repeated == {
        (name, str(getattr(settings, name.lower()))) for name in names
    }
