# Third-party imports
from pydantic import BaseModel, Field

# Local imports
from fetchly.domain.enums import Platform


class Link(BaseModel, frozen=True):
    platform: Platform = Field(description="Platform the link belongs to")
    url: str = Field(
        description=(
            "Link in canonical form: the same post always gives the same URL"
        )
    )
