# Standard library imports
from collections.abc import Mapping
from typing import Optional

# Local imports
from fetchly.domain.enums import Platform
from fetchly.platforms.base import PlatformProfile
from fetchly.platforms.facebook import Facebook
from fetchly.platforms.instagram import Instagram
from fetchly.platforms.reddit import Reddit
from fetchly.platforms.tiktok import TikTok
from fetchly.platforms.twitter import Twitter
from fetchly.platforms.youtube import YouTube

# To support another platform, add it to `Platform`, describe it in a
# module next to this one and put it here
PROFILES: Mapping[Platform, PlatformProfile] = {
    profile.platform: profile
    for profile in (
        TikTok(),
        Instagram(),
        YouTube(),
        Twitter(),
        Reddit(),
        Facebook(),
    )
}

_BY_HOST: Mapping[str, PlatformProfile] = {
    host: profile for profile in PROFILES.values() for host in profile.hosts
}


def profile_for_host(host: str) -> Optional[PlatformProfile]:
    return _BY_HOST.get(host.lower().rstrip(".").removeprefix("www."))
