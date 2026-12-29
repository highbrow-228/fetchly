# Standard library imports
from typing import Optional

# Third-party imports
from pydantic import BaseModel, Field

# Local imports
from fetchly.cache.models import CachedItem
from fetchly.db.models import JobEventRecord
from fetchly.extractors.enums import MediaKind, Result
from fetchly.extractors.models import MediaItem
from fetchly.telemetry.config import telemetry_settings


class Outcome(BaseModel, frozen=True):
    result: Result = Field(
        description=(
            "How the job ended, e.g. ok, error, no_media; goes to logs,"
            " metrics and the DB"
        )
    )
    from_cache: bool = Field(
        default=False,
        description=(
            "True if the media was sent from the cache, without downloading"
        ),
    )
    own_failure: Optional[Result] = Field(
        default=None,
        description=(
            "Why our own tools failed when the helper bot delivered the media"
            " instead; None = the helper bot was not needed"
        ),
    )
    helper_refusal: Optional[str] = Field(
        default=None,
        description=(
            "Text the helper bot answered instead of media, shown to the user;"
            " None = no such answer"
        ),
    )
    detail: Optional[str] = Field(
        default=None,
        description=(
            "What went wrong in the tools' own words, without links, shown to"
            " the user; None = nothing to add to the result"
        ),
    )
    duration_ms: int = Field(
        default=0,
        description=(
            "How long the download took, in milliseconds; 0 if nothing was"
            " downloaded"
        ),
    )
    size_bytes: int = Field(
        default=0,
        description=(
            "Total size of the downloaded files, in bytes; 0 if nothing was"
            " downloaded"
        ),
    )


class Outgoing(BaseModel, frozen=True):
    kind: MediaKind = Field(
        description="Type of the file: photo, video or animation"
    )
    media: str = Field(
        description=(
            "A Telegram file_id, or a file:// path the local Bot API server"
            " can read"
        )
    )
    width: Optional[int] = Field(
        default=None, description="Video width in pixels; None = unknown"
    )
    height: Optional[int] = Field(
        default=None, description="Video height in pixels; None = unknown"
    )
    duration: Optional[int] = Field(
        default=None, description="Video length in seconds; None = unknown"
    )

    @classmethod
    def from_file(cls, item: MediaItem) -> "Outgoing":
        return cls(
            kind=item.kind,
            media=item.path.as_uri(),
            width=item.width,
            height=item.height,
            duration=item.duration,
        )

    @classmethod
    def from_cache(cls, item: CachedItem) -> "Outgoing":
        return cls(kind=item.kind, media=item.file_id)


class SendProgress(BaseModel, frozen=True):
    total: int = Field(
        description=(
            "How many files the post had when the progress was saved; a"
            " retry that finds another number starts over"
        )
    )
    items: list[CachedItem] = Field(
        description="Files already in the chat, in the order they were sent"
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


class JobEvents(BaseModel, frozen=True):
    events: list[JobEventRecord] = Field(
        description="The matching events, oldest first"
    )
