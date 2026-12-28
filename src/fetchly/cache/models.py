# Standard library imports
from typing import Optional

# Third-party imports
from pydantic import BaseModel, Field

# Local imports
from fetchly.extractors.enums import MediaKind


class CachedItem(BaseModel, frozen=True):
    kind: MediaKind = Field(
        description="Type of the file: photo, video or animation"
    )
    file_id: str = Field(
        description=(
            "Telegram's id of a file it already stores; sending by this id"
            " needs no upload"
        )
    )


class CachedMedia(BaseModel, frozen=True):
    items: list[CachedItem] = Field(
        description="Files of one post, in the order they are sent"
    )
    caption: Optional[str] = Field(
        description=(
            "Text sent under the media, as Telegram HTML; None = no caption"
        )
    )
