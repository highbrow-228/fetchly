# Standard library imports
from typing import Optional
from urllib.parse import urlsplit

# Local imports
from fetchly.links.config import links_settings
from fetchly.links.enums import Platform


def platform_for_host(host: str) -> Optional[Platform]:
    return links_settings.hosts.get(
        host.lower().rstrip(".").removeprefix("www.")
    )


def detect_platform(url: str) -> Optional[Platform]:
    return platform_for_host(urlsplit(url).hostname or "")
