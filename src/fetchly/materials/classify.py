# Standard library imports
from urllib.parse import urlsplit

# Local imports
from fetchly.domain.enums import MediaKind
from fetchly.extractors.models import MediaResult
from fetchly.materials.enums import MaterialKind
from fetchly.platforms.registry import PROFILES


def classify(url: str, media: MediaResult) -> MaterialKind:
    """Tell what was downloaded from `url`.

    A story wins over the rest, whatever files it has. Several files are an
    album; one file is a photo or a video.
    """
    # Either the extractor read it in the metadata or the link says so
    if media.is_story or PROFILES[media.platform].names_story(
        urlsplit(url).path
    ):
        return MaterialKind.STORY

    if len(media.items) > 1:
        return MaterialKind.ALBUM

    if media.items[0].kind is MediaKind.PHOTO:
        return MaterialKind.PHOTO

    return MaterialKind.VIDEO
