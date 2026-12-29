# Third-party imports
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class FallbackSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="FALLBACK_")

    # Helper bot
    poll_seconds: int = Field(
        default=2,
        description="Seconds between two looks for the answer of a helper",
    )
    settle_seconds: int = Field(
        default=5,
        description=(
            "Seconds without a new message after which the answer is taken"
            " as complete; albums and multi-part answers arrive as several"
            " messages"
        ),
    )
    late_answer_seconds: int = Field(
        default=60,
        description=(
            "Seconds the lock is kept after an unanswered link, so that a"
            " late answer is not mistaken for the answer to the next link"
        ),
    )
    queue_timeouts: int = Field(
        default=3,
        description="How many answer timeouts a job waits for its turn",
    )
    history_limit: int = Field(
        default=50,
        description="Most messages read from the chat with a helper at once",
    )
    refusal_prefixes: tuple[str, ...] = Field(
        default=(
            "помилка",
            "не вдалося",
            "ошибка",
            "не удалось",
            "error",
            "⛔",
            "❌",
            "🚫",
        ),
        description=(
            "How the helpers start a refusal, lower case; any other text"
            ' ("please wait", ads) is ignored'
        ),
    )
    hide_buttons: tuple[str, ...] = Field(
        default=("приховати", "скрыть", "hide"),
        description="Lower-case labels of the button that hides an answer",
    )
    refusal_max_length: int = Field(
        default=1000,
        description="Longest refusal text shown to the user, in characters",
    )

    # Login
    session_key: str = Field(
        default="fetchly:helper:session",
        description="Redis key with the session of the helper account",
    )
    bearer_prefix: str = Field(
        default="Bearer ",
        description="Start of the Authorization header before the token",
    )


fallback_settings = FallbackSettings()
