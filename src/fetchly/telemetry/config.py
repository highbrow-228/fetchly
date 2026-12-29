# Standard library imports
from typing import Self

# Third-party imports
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class TelemetrySettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="TELEMETRY_")

    trace_max_events: int = Field(
        default=200,
        ge=1,
        description=(
            "Most log events kept for one attempt of a job; a job that logs"
            " more is stuck in a loop and the rest adds nothing"
        ),
    )
    trace_max_value_length: int = Field(
        default=2000,
        ge=1,
        description=(
            "Longest text of one field of a kept log event, in characters;"
            " tracebacks are the long ones"
        ),
    )
    readiness_timeout_seconds: float = Field(
        default=2,
        gt=0,
        description=(
            "Longest /readyz waits for Redis or Postgres to answer, in"
            " seconds, before it calls the part unavailable"
        ),
    )
    bearer_prefix: str = Field(
        default="Bearer ",
        description="Start of the Authorization header before the token",
    )
    events_page_size: int = Field(
        default=200,
        ge=1,
        description="Job events GET /events returns when no limit is given",
    )
    events_max_page_size: int = Field(
        default=2000,
        ge=1,
        description="Most job events GET /events returns in one answer",
    )

    @model_validator(mode="after")
    def _page_fits_the_maximum(self) -> Self:
        if self.events_page_size > self.events_max_page_size:
            raise ValueError("events_page_size is above events_max_page_size")

        return self


telemetry_settings = TelemetrySettings()
