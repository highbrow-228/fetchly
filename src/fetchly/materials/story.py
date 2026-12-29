# Local imports
from fetchly.extractors.models import MediaResult
from fetchly.materials.sound import photos_with_sound_as_video


class StoryParser:
    """Stories of every platform.

    Photos with a sound track become one video, however many there are, the
    way the app plays the story. A video story is sent as it is.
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
