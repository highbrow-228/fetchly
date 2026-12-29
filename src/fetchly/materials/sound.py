# Local imports
from fetchly.domain.enums import MediaKind
from fetchly.extractors.errors import ExtractionTimeoutError
from fetchly.extractors.models import MediaResult
from fetchly.extractors.slideshow import build_slideshow
from fetchly.materials.config import materials_settings


class PhotosWithSoundParser:
    """Photos that came with a sound track become one video, however many
    there are, the way the app plays them.

    For one photo and for a story. Returned as it is when there is no
    sound, when a video is among the photos, or when ffmpeg could not make
    the video.
    """

    def __init__(self, *, max_seconds: int, timeout_seconds: int) -> None:
        self._max_seconds = max_seconds
        self._timeout_seconds = timeout_seconds

    async def parse(self, media: MediaResult) -> MediaResult:
        if media.sound is None or any(
            item.kind is not MediaKind.PHOTO for item in media.items
        ):
            return media

        try:
            video = await build_slideshow(
                [item.path for item in media.items],
                media.sound,
                max_seconds=self._max_seconds,
                timeout_seconds=min(
                    self._timeout_seconds,
                    materials_settings.slideshow_timeout_seconds,
                ),
            )
        except (ExtractionTimeoutError, OSError):
            # The photos are downloaded already, better them than nothing
            return media

        return media.model_copy(update={"items": [video]}) if video else media
