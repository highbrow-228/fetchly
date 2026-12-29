# Standard library imports
from typing import Any, Optional

# Local imports
from fetchly.domain.enums import Platform
from fetchly.platforms.base import PlatformProfile


class Reddit(PlatformProfile):
    platform = Platform.REDDIT
    hosts = frozenset(
        {
            "reddit.com",
            "old.reddit.com",
            "new.reddit.com",
            "redd.it",
            "v.redd.it",
            "i.redd.it",
        }
    )
    short_hosts = frozenset({"redd.it", "v.redd.it", "i.redd.it"})
    post_path = (
        r"(/(r|u|user)/[^/]+)?/comments/\w+(/[^/]*(/\w+)?)?|/r/[^/]+/s/\w+"
        r"|/gallery/\w+"
    )
    ytdlp_extractors = (r"reddit",)
    gallery_dl_module = "reddit"

    def gallery_dl_fields(self, meta: dict[str, Any]) -> dict[str, Any]:
        return {"uploader": meta.get("author")}

    def profile_url(self, entry: dict[str, Any]) -> Optional[str]:
        if not entry.get("uploader"):
            return None

        return f"https://www.reddit.com/user/{entry['uploader']}/"
