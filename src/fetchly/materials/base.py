# Standard library imports
from typing import Protocol

# Local imports
from fetchly.extractors.models import MediaResult


class MaterialParser(Protocol):
    async def parse(self, media: MediaResult) -> MediaResult:
        """Turn the downloaded files of one material into what is sent.

        The files stay in the workdir of `media`.
        """
        ...
