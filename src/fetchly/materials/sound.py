# Local imports
from fetchly.extractors.enums import MediaKind
from fetchly.extractors.errors import ExtractionTimeoutError
from fetchly.extractors.models import MediaResult
from fetchly.extractors.slideshow import build_slideshow

# Longest one ffmpeg step of a slideshow may take
# past it the photos are sent as they are
_SLIDESHOW_TIMEOUT_SECONDS = 120


async def photos_with_sound_as_video(
    media: MediaResult, *, max_seconds: int, timeout_seconds: int
) -> MediaResult:
    """Photos that came with a sound track become one video.

    Returned as it is when there is no sound, when a video is among the
    photos, or when ffmpeg could not make the video.
    """
    if media.sound is None or any(
        item.kind is not MediaKind.PHOTO for item in media.items
    ):
        return media

    try:
        video = await build_slideshow(
            [item.path for item in media.items],
            media.sound,
            max_seconds=max_seconds,
            timeout_seconds=min(timeout_seconds, _SLIDESHOW_TIMEOUT_SECONDS),
        )
    except (ExtractionTimeoutError, OSError):
        # The photos are downloaded already, better them than nothing
        return media

    return media.model_copy(update={"items": [video]}) if video else media
