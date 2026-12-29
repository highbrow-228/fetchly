# Third-party imports
from pydantic import Field, NonNegativeInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="WORKER_")

    retry_delays_seconds: tuple[NonNegativeInt, ...] = Field(
        default=(10, 60, 300),
        min_length=1,
        description=(
            "Seconds a failed job waits before its 2nd, 3rd and 4th try; the"
            " last value repeats for later tries. What a platform refuses"
            " now it often gives a little later"
        ),
    )
    stale_file_id_markers: tuple[str, ...] = Field(
        default=("file identifier", "file reference", "file_id"),
        description=(
            "Telegram's words for a file_id it no longer accepts; other 400s"
            " are about the chat"
        ),
    )
    telegram_album_size: int = Field(
        default=10,
        ge=1,
        le=10,
        description="Most files Telegram takes in one album",
    )
    failure_reaction: str = Field(
        default="🤷",
        description="Emoji left on a message whose link could not be sent",
    )
    login_streak: int = Field(
        default=3,
        ge=1,
        description=(
            "Login refusals in a row after which the owner is told the"
            " cookies are dead; private posts need a login too, so one"
            " refusal proves nothing"
        ),
    )


worker_settings = WorkerSettings()
