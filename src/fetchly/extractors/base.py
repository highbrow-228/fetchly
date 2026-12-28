# Standard library imports
from typing import Protocol

# Local imports
from fetchly.extractors.models import MediaResult


class Extractor(Protocol):
    name: str

    def supports(self, url: str) -> bool: ...

    async def extract(self, url: str) -> MediaResult: ...
