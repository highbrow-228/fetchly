# Third-party imports
from aiogram.enums import ChatMemberStatus
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class GatewaySettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="GATEWAY_")

    accepted_reaction: str = Field(
        default="👀",
        description="Emoji put on a message whose link went into the queue",
    )

    # Access
    presence_ttl_seconds: int = Field(
        default=600,
        gt=0,
        description=(
            'Seconds the answer "is a trusted user in this chat" is'
            " remembered"
        ),
    )
    absent_statuses: tuple[ChatMemberStatus, ...] = Field(
        default=(ChatMemberStatus.LEFT, ChatMemberStatus.KICKED),
        description="Member statuses that mean the user is not in the chat",
    )
    gone_statuses: frozenset[str] = Field(
        default=frozenset({"left", "kicked"}),
        description="Member statuses that mean the bot is out of the chat",
    )

    # Commands
    stats_window_hours: int = Field(
        default=24, gt=0, description="Hours the /stats command reports on"
    )

    # Bootstrap
    logout_marker: str = Field(
        default="fetchly:cloud-logout-done",
        min_length=1,
        description=(
            "Redis key that says the bot has logged out of the cloud Bot API"
        ),
    )


gateway_settings = GatewaySettings()
