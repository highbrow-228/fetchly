# Standard library imports
from enum import StrEnum


class MaterialKind(StrEnum):
    """What a link turned out to be; picks the parser that shapes it."""

    STORY = "story"
    VIDEO = "video"
    ALBUM = "album"
    PHOTO = "photo"
