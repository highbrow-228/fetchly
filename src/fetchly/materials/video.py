# Local imports
from fetchly.extractors.models import MediaResult


class VideoParser:
    """A post with one video or animation, sent as it is."""

    async def parse(self, media: MediaResult) -> MediaResult:
        return media
