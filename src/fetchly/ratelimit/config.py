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
        description="Seconds over which the links of one chat are counted",
    )

    # Send
    send_chat_window_seconds: int = Field(
        default=60,
        description=(
            "Seconds over which the messages sent to one chat are counted"
        ),
    )
    send_global_window_seconds: int = Field(
        default=1,
        description=(
            "Seconds over which the messages sent to all chats are counted"
        ),
    )


ratelimit_settings = RatelimitSettings()
