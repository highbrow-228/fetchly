# Standard library imports
from collections.abc import Mapping

# Local imports
from fetchly.config import Settings
from fetchly.materials.album import AlbumParser
from fetchly.materials.base import MaterialParser
from fetchly.materials.enums import MaterialKind
from fetchly.materials.photo import PhotoParser
from fetchly.materials.story import StoryParser
from fetchly.materials.video import VideoParser


def build_parsers(settings: Settings) -> Mapping[MaterialKind, MaterialParser]:
    """One parser per kind of material.

    To handle another kind, add it to `MaterialKind`, teach `classify` to
    tell it and put its parser here.
    """
    max_seconds = settings.max_duration_seconds
    timeout_seconds = settings.download_timeout_seconds

    return {
        MaterialKind.STORY: StoryParser(
            max_seconds=max_seconds, timeout_seconds=timeout_seconds
        ),
        MaterialKind.VIDEO: VideoParser(),
        MaterialKind.ALBUM: AlbumParser(),
        MaterialKind.PHOTO: PhotoParser(
            max_seconds=max_seconds, timeout_seconds=timeout_seconds
        ),
    }
