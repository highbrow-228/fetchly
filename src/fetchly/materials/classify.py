# Standard library imports
from urllib.parse import urlsplit

# Local imports
from fetchly.extractors.enums import MediaKind
from fetchly.extractors.models import MediaResult
from fetchly.links.enums import Platform
from fetchly.materials.config import materials_settings
from fetchly.materials.enums import MaterialKind


def classify(url: str, media: MediaResult) -> MaterialKind:
    """Tell what was downloaded from `url`.

    A story wins over the rest, whatever files it has. Several files are an
    album; one file is a photo or a video.
    """
    if media.is_story or (
        # Instagram names a story in the link
        # TikTok only in the metadata, which the extractor has read
        media.platform is Platform.INSTAGRAM
        and urlsplit(url).path.startswith(
            materials_settings.instagram_story_path
        )
    ):
        return MaterialKind.STORY

    if len(media.items) > 1:
        return MaterialKind.ALBUM

    if media.items[0].kind is MediaKind.PHOTO:
        return MaterialKind.PHOTO

    return MaterialKind.VIDEO
