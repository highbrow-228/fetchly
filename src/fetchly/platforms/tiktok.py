# Standard library imports
import re
from typing import Any, Optional

# Local imports
from fetchly.domain.enums import Platform
from fetchly.platforms.base import PlatformProfile, as_dict


class TikTok(PlatformProfile):
    platform = Platform.TIKTOK
    hosts = frozenset(
        {"tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"}
    )
    short_hosts = frozenset({"vm.tiktok.com", "vt.tiktok.com"})
    post_path = r"/@[^/]+/(video|photo)/\d+|/t/\w+"
    ytdlp_extractors = (r"tiktok.*", r"vm\.tiktok")
    gallery_dl_module = "tiktok"
    caption_has_track = True

    def gallery_dl_fields(self, meta: dict[str, Any]) -> dict[str, Any]:
        author, music = as_dict(meta.get("author")), as_dict(meta.get("music"))
        handle = author.get("uniqueId") or meta.get("user")

        return {
            "uploader": author.get("nickname") or handle,
            "uploader_url": (
                f"https://www.tiktok.com/@{handle}" if handle else None
            ),
            "view_count": as_dict(meta.get("stats")).get("playCount"),
            # Country code of the upload
            "location": meta.get("locationCreated"),
            "track": music.get("title"),
            "artist": music.get("authorName"),
            "track_url": self._music_url(music),
        }

    def _music_url(self, music: dict[str, Any]) -> Optional[str]:
        if not music.get("id"):
            return None

        # TikTok resolves the page by the trailing id
        # the slug is only cosmetic
        slug = re.sub(
            r"[^a-z0-9]+", "-", str(music.get("title") or "").lower()
        ).strip("-")

        return f"https://www.tiktok.com/music/{slug or 'sound'}-{music['id']}"
