# Standard library imports
from enum import StrEnum


class Platform(StrEnum):
    TIKTOK = "tiktok"
    INSTAGRAM = "instagram"
    YOUTUBE = "youtube"
    TWITTER = "twitter"
    REDDIT = "reddit"
    FACEBOOK = "facebook"


class MediaKind(StrEnum):
    PHOTO = "photo"
    VIDEO = "video"
    ANIMATION = "animation"


class Result(StrEnum):
    """How a job ended; goes to logs, metrics and the downloads table."""

    OK = "ok"
    ERROR = "error"
    FAILED = "failed"
    TIMEOUT = "timeout"
    NO_MEDIA = "no_media"
    TOO_LARGE = "too_large"
    TOO_LONG = "too_long"
    LOGIN_REQUIRED = "login_required"
    BLOCKED = "blocked"
    PAUSED = "paused"
