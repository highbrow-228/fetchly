# Standard library imports
from typing import Any

# Local imports
from fetchly.domain.enums import Platform
from fetchly.platforms.base import PlatformProfile, as_dict


class Twitter(PlatformProfile):
    platform = Platform.TWITTER
    hosts = frozenset(
        {"twitter.com", "mobile.twitter.com", "x.com", "mobile.x.com"}
    )
    post_path = r"/(i/web|[^/]+)/status(es)?/\d+(/(photo|video)/\d+)?"
    ytdlp_extractors = (r"twitter.*",)
    gallery_dl_module = "twitter"

    def gallery_dl_fields(self, meta: dict[str, Any]) -> dict[str, Any]:
        author = as_dict(meta.get("author"))
        handle = author.get("name")

        return {
            "uploader": author.get("nick") or handle,
            "uploader_url": f"https://x.com/{handle}" if handle else None,
            # 0 means "not reported"
            "view_count": meta.get("view_count") or None,
        }
