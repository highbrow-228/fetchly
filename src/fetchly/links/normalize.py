# Standard library imports
from typing import Optional
from urllib.parse import urlsplit

# Local imports
from fetchly.links.models import Link
from fetchly.platforms.registry import profile_for_host


def parse_link(raw: str) -> Optional[Link]:
    """Return the normalized link, or None if the URL is not supported."""
    candidate = raw.strip()
    if "://" not in candidate:
        candidate = "https://" + candidate

    try:
        parts = urlsplit(candidate)
    except ValueError:
        # An unclosed IPv6 bracket and the like
        return None

    # "tiktok.com." is the same host, the link must not get a cache key
    # of its own
    host = (parts.hostname or "").lower().rstrip(".")
    profile = profile_for_host(host)
    if profile is None or parts.scheme not in ("http", "https"):
        return None

    url = profile.canonical_url(host, parts.path, parts.query)

    return Link(platform=profile.platform, url=url) if url else None
