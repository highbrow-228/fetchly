# Third-party imports
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class QueueSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="QUEUE_")

    dead_max_length: int = Field(
        default=1000,
        ge=1,
        description=(
            "About how many given-up jobs the dead stream keeps; older ones"
            " are dropped for good, they hold links and chat ids"
        ),
    )


queue_settings = QueueSettings()
