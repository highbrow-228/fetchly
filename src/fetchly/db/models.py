# Standard library imports
from datetime import datetime
from typing import Any, Optional

# Third-party imports
from pydantic import BaseModel, Field

# Local imports
from fetchly.telemetry.config import telemetry_settings


class PlatformStats(BaseModel, frozen=True):
    platform: str = Field(description="Platform name, e.g. tiktok")
    total: int = Field(
        description="Number of links handled since the requested date"
    )
    succeeded: int = Field(
        description="How many of them ended with media sent to the chat"
    )
    from_cache: int = Field(
        description=(
            "How many of them were answered from the cache, without"
            " downloading"
        )
    )


class JobEventRecord(BaseModel, frozen=True):
    at: datetime = Field(description="When the event was logged, in UTC")
    job_id: str = Field(
        description="Id the link got when it was queued, same on every try"
    )
    attempt: int = Field(description="Which try of the job logged the event")
    chat_id: int = Field(description="Chat the link was posted in")
    message_id: int = Field(description="Message with the link")
    platform: str = Field(description="Platform name, e.g. tiktok")
    url: str = Field(description="The link, in canonical form")
    level: str = Field(description="Log level: info, warning, error")
    event: str = Field(
        description="Name of the event, e.g. extractor_failed, media_sent"
    )
    fields: dict[str, Any] = Field(
        description="The rest of the log line, as JSON values"
    )


class JobEventFilter(BaseModel, frozen=True):
    job_id: Optional[str] = Field(
        default=None, description="Only the events of this job"
    )
    url: Optional[str] = Field(
        default=None,
        description="Only the jobs whose link contains this text",
    )
    platform: Optional[str] = Field(
        default=None, description="Only this platform, e.g. instagram"
    )
    event: Optional[str] = Field(
        default=None,
        description="Only the events with this name, e.g. extractor_failed",
    )
    level: Optional[str] = Field(
        default=None, description="Only this log level, e.g. warning"
    )
    limit: int = Field(
        default=telemetry_settings.events_page_size,
        ge=1,
        le=telemetry_settings.events_max_page_size,
        description="How many of the newest matching events to return",
    )
