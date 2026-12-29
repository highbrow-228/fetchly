# Local imports
from fetchly.extractors.models import MediaResult


class AlbumParser:
    """A post with several photos or videos.

    The files are sent as they are, in post order. A sound track that came
    with the photos is not sent.
    """

    async def parse(self, media: MediaResult) -> MediaResult:
        return media
