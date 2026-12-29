# Standard library imports
from pathlib import Path
from typing import Optional

# Third-party imports
from pydantic import BaseModel, Field, SecretStr

# Local imports
from fetchly.extractors.enums import MediaKind
from fetchly.links.enums import Platform


class MediaItem(BaseModel, frozen=True):
    kind: MediaKind = Field(
        description="Type of the file: photo, video or animation"
    )
    path: Path = Field(description="Where the downloaded file is on disk")
    width: Optional[int] = Field(
        default=None, description="Width in pixels; None = unknown"
    )
    height: Optional[int] = Field(
        default=None, description="Height in pixels; None = unknown"
    )
    duration: Optional[int] = Field(
        default=None, description="Video length in seconds; None = unknown"
    )


class MediaResult(BaseModel, frozen=True):
    platform: Platform = Field(description="Platform the media came from")
    media_id: str = Field(
        description="Id of the post, unique within the platform"
    )
    extractor: str = Field(
        description="Tool that downloaded the media: yt-dlp or gallery-dl"
    )
    items: list[MediaItem] = Field(
        description="Downloaded files, in the order they appear in the post"
    )
    workdir: Path = Field(
        description=(
            "Temporary directory with the files; whoever gets this result must"
            " delete it"
        )
    )
    caption: Optional[str] = Field(
        default=None,
        description=(
            "Text sent under the media, as Telegram HTML; None = no caption"
        ),
    )
    sound: Optional[Path] = Field(
        default=None,
        description=(
            "Sound track that came with the photos of the post, not sent on"
            " its own; None = the post has none"
        ),
    )
    is_story: bool = Field(
        default=False,
        description=(
            "The metadata of the tool says the post is a story; False also"
            " when the tool cannot tell"
        ),
    )

    @property
    def size_bytes(self) -> int:
        return sum(item.path.stat().st_size for item in self.items)


class ExtractorOptions(BaseModel, frozen=True):
    timeout_seconds: int = Field(
        description=(
            "Seconds one yt-dlp / gallery-dl run may take before it is killed"
        )
    )
    max_bytes: int = Field(
        description="Files larger than this many bytes are not downloaded"
    )
    max_duration_seconds: int = Field(
        description="Videos longer than this many seconds are not downloaded"
    )
    max_height: int = Field(
        description=(
            "Wanted video height in pixels: the best quality not taller than"
            " it is picked"
        )
    )
    max_items: int = Field(
        description=(
            "How many photos/videos are taken from one post; the rest are"
            " skipped"
        )
    )
    proxies: dict[Platform, SecretStr] = Field(
        description="Proxy URL per platform; empty = connect directly"
    )


class VideoInfo(BaseModel, frozen=True):
    width: Optional[int] = Field(
        description="Frame width in pixels; None = unknown"
    )
    height: Optional[int] = Field(
        description="Frame height in pixels; None = unknown"
    )
    duration: Optional[int] = Field(
        description="Length in seconds; None = unknown"
    )


class ProcessOutput(BaseModel, frozen=True):
    returncode: int = Field(
        description="Exit code of the process; negative = killed by a signal"
    )
    stdout: str = Field(description="What the process printed to stdout")
    stderr: str = Field(description="What the process printed to stderr")

    @property
    def text(self) -> str:
        return (self.stdout + "\n" + self.stderr).lower()
