# Standard library imports
from typing import Any, Optional

# Local imports
from fetchly.domain.enums import Platform
from fetchly.platforms.base import PlatformProfile


class Instagram(PlatformProfile):
    platform = Platform.INSTAGRAM
    hosts = frozenset({"instagram.com", "instagr.am"})
    post_path = (
        r"/([^/]+/)?(p|reel|reels|tv)/[\w-]+|/share/((p|reel)/)?[\w-]+"
        r"|/stories/[^/]+/\d+"
    )
    ytdlp_extractors = (r"instagram.*",)
    gallery_dl_module = "instagram"

    def names_story(self, path: str) -> bool:
        # TikTok names a story only in the metadata
        # which the extractor has read
        return path.startswith("/stories/")

    def gallery_dl_fields(self, meta: dict[str, Any]) -> dict[str, Any]:
        return {
            "uploader": meta.get("fullname") or meta.get("username"),
            "channel": meta.get("username"),
            "location": meta.get("location_name"),
        }

    def profile_url(self, entry: dict[str, Any]) -> Optional[str]:
        if not entry.get("channel"):
            return None

        return f"https://www.instagram.com/{entry['channel']}/"
