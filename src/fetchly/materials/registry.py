# Standard library imports
from collections.abc import Mapping

# Local imports
from fetchly.config import Settings
from fetchly.materials.as_is import AsIsParser
from fetchly.materials.base import MaterialParser
from fetchly.materials.enums import MaterialKind
from fetchly.materials.sound import PhotosWithSoundParser


def build_parsers(settings: Settings) -> Mapping[MaterialKind, MaterialParser]:
    """One parser per kind of material; kinds that are handled alike share
    one.

    To handle another kind, add it to `MaterialKind`, teach `classify` to
    tell it and put its parser here.
    """
    as_is = AsIsParser()
    with_sound = PhotosWithSoundParser(
        max_seconds=settings.max_duration_seconds,
        timeout_seconds=settings.download_timeout_seconds,
    )

    return {
        MaterialKind.STORY: with_sound,
        MaterialKind.VIDEO: as_is,
        MaterialKind.ALBUM: as_is,
        MaterialKind.PHOTO: with_sound,
    }
