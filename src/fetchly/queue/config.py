# Third-party imports
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class QueueSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="QUEUE_")

    stream: str = Field(
        default="fetchly:jobs",
        min_length=1,
        description="Redis stream with the jobs",
    )
    dead_stream: str = Field(
        default="fetchly:jobs:dead",
        min_length=1,
        description="Redis stream with the jobs that were given up on",
    )
    dead_max_length: int = Field(
        default=1000,
        ge=1,
        description=(
            "About how many given-up jobs the dead stream keeps; older ones"
            " are dropped for good, they hold links and chat ids"
        ),
    )
    group: str = Field(
        default="workers",
        min_length=1,
        description="Consumer group the workers read the stream as",
    )
    delayed: str = Field(
        default="fetchly:jobs:delayed",
        min_length=1,
        description=(
            "Redis sorted set with the jobs waiting for their next try:"
            ' "<entry id>|<fields as JSON>" by due time'
        ),
    )


queue_settings = QueueSettings()
