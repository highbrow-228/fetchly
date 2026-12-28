# Third-party imports
from pydantic import BaseModel, Field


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
