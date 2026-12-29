# Local imports
from fetchly.extractors.models import MediaResult
from fetchly.materials.sound import photos_with_sound_as_video


class PhotoParser:
    """A post with one photo.

    With a sound track the photo becomes a video with that sound; without
    one it is sent as a photo.
    """

    def __init__(self, *, max_seconds: int, timeout_seconds: int) -> None:
        self._max_seconds = max_seconds
        self._timeout_seconds = timeout_seconds

    async def parse(self, media: MediaResult) -> MediaResult:
        return await photos_with_sound_as_video(
            media,
            max_seconds=self._max_seconds,
            timeout_seconds=self._timeout_seconds,
        )
