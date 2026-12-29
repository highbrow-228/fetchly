# Standard library imports
import re
from typing import Optional
from urllib.parse import parse_qs

# Local imports
from fetchly.domain.enums import Platform
from fetchly.platforms.base import PlatformProfile


class YouTube(PlatformProfile):
    platform = Platform.YOUTUBE
    hosts = frozenset(
        {"youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
    )
    # Not used: every form of the link is reduced to /watch?v=<id> below
    post_path = r"/watch"
    ytdlp_extractors = (r"youtube.*",)

    def canonical_url(self, host: str, path: str, query: str) -> Optional[str]:
        video_id: Optional[str] = None

        if host.endswith("youtu.be"):
            video_id = path.strip("/").split("/")[0]
        elif path == "/watch":
            video_id = parse_qs(query).get("v", [""])[0]
        else:
            # The paths that carry the video id in the path
            for prefix in ("/shorts/", "/live/", "/embed/"):
                if path.startswith(prefix):
                    video_id = path.removeprefix(prefix).split("/")[0]

        # A decoded query value may carry "&" and smuggle other parameters in
        if not video_id or not re.fullmatch(r"[A-Za-z0-9_-]+", video_id):
            return None

        return f"https://www.youtube.com/watch?v={video_id}"
