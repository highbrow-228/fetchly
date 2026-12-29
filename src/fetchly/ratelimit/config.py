# Third-party imports
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RatelimitSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="RATELIMIT_")

    # Intake
    intake_window_seconds: int = Field(
        default=60,
        gt=0,
        description=(
            "Seconds over which the links of one user and of one chat are"
            " counted; the per-minute limits are scaled to it"
        ),
    )

    # Send
    send_chat_window_seconds: int = Field(
        default=60,
        gt=0,
        description=(
            "Seconds over which the messages sent to one chat are counted;"
            " the per-minute limit is scaled to it"
        ),
    )
    send_global_window_seconds: int = Field(
        default=1,
        gt=0,
        description=(
            "Seconds over which the messages sent to all chats are counted;"
            " the per-second limit is scaled to it"
        ),
    )


ratelimit_settings = RatelimitSettings()
