# Local imports
from fetchly.extractors.models import MediaResult


class AsIsParser:
    """The files are sent as they are, in post order.

    For one video or animation, and for a post with several photos or
    videos. A sound track that came with the photos of an album is not sent.
    """

    async def parse(self, media: MediaResult) -> MediaResult:
        return media
