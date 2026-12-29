# Standard library imports
from typing import Optional
from urllib.parse import urlsplit

# Local imports
from fetchly.domain.enums import Platform
from fetchly.platforms.registry import profile_for_host


def detect_platform(url: str) -> Optional[Platform]:
    profile = profile_for_host(urlsplit(url).hostname or "")

    return profile.platform if profile else None
