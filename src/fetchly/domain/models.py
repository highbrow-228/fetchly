# Standard library imports
from datetime import datetime
from typing import Any

# Third-party imports
from pydantic import BaseModel, Field


class LogEvent(BaseModel, frozen=True):
    at: datetime = Field(description="When the event was logged, in UTC")
    level: str = Field(description="Log level: info, warning, error")
    event: str = Field(
        description="Name of the event, e.g. extractor_failed, media_sent"
    )
    fields: dict[str, Any] = Field(
        description="The rest of the log line, as JSON values"
    )
