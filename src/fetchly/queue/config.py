# Third-party imports
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class QueueSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="QUEUE_")

    stream: str = Field(
        default="fetchly:jobs", description="Redis stream with the jobs"
    )
    dead_stream: str = Field(
        default="fetchly:jobs:dead",
        description="Redis stream with the jobs that were given up on",
    )
    group: str = Field(
        default="workers",
        description="Consumer group the workers read the stream as",
    )
    delayed: str = Field(
        default="fetchly:jobs:delayed",
        description=(
            "Redis sorted set with the jobs waiting for their next try:"
            ' "<entry id>|<fields as JSON>" by due time'
        ),
    )


queue_settings = QueueSettings()
