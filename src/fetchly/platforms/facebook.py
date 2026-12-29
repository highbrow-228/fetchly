# Standard library imports
from typing import Any, Optional
from urllib.parse import parse_qs, urlencode, urlunsplit

# Local imports
from fetchly.domain.enums import Platform
from fetchly.platforms.base import PlatformProfile


class Facebook(PlatformProfile):
    platform = Platform.FACEBOOK
    hosts = frozenset(
        {"facebook.com", "m.facebook.com", "web.facebook.com", "fb.watch"}
    )
    short_hosts = frozenset({"fb.watch"})
    post_path = (
        r"/reel/\d+|/share(/[vrp])?/\w+|/videos/\d+"
        r"|/[^/]+/(videos|posts)/([^/]+/)?\w+"
        r"|/groups/[^/]+/(permalink|posts)/\d+|/[^/]+/photos/[^/]+/\d+"
    )
    ytdlp_extractors = (r"facebook.*",)
    gallery_dl_module = "facebook"

    def canonical_url(self, host: str, path: str, query: str) -> Optional[str]:
        # The pages whose post is named by the query string
        if path.rstrip("/") in (
            "/watch",
            "/photo",
            "/photo.php",
            "/video.php",
            "/story.php",
            "/permalink.php",
        ):
            params = parse_qs(query)
            # These identify the media, everything else is tracking noise
            post_params = urlencode(
                [
                    (name, params[name][0])
                    for name in ("v", "story_fbid", "fbid", "id")
                    if name in params
                ]
            )
            if post_params:
                return urlunsplit(
                    (
                        "https",
                        host.removeprefix("www."),
                        path.rstrip("/"),
                        post_params,
                        "",
                    )
                )

        return super().canonical_url(host, path, query)

    def gallery_dl_fields(self, meta: dict[str, Any]) -> dict[str, Any]:
        return {
            "uploader": meta.get("username"),
            "uploader_id": meta.get("user_id"),
        }

    def profile_url(self, entry: dict[str, Any]) -> Optional[str]:
        if not entry.get("uploader_id"):
            return None

        return f"https://www.facebook.com/{entry['uploader_id']}"
