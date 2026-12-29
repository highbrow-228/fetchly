# Standard library imports
import re
from html import escape
from typing import Any, Optional

# Local imports
from fetchly.extractors.config import extractors_settings
from fetchly.links.enums import Platform


def build_caption(platform: Platform, entry: dict[str, Any]) -> str:
    """Telegram HTML built from one yt-dlp metadata entry."""
    lines = [
        f"👤 {_author(platform, entry)}",
        f"📅 {_date(entry.get('upload_date'))}",
        f"👁️ {_views(entry.get('view_count'))}",
        f"🌍 {_text(entry.get('location'))}",
    ]

    if platform is Platform.TIKTOK:
        lines.append(f"🎵 {_track(entry)}")

    return "\n".join(lines)


def from_gallery_dl(
    platform: Platform, meta: dict[str, Any]
) -> dict[str, Any]:
    """Maps gallery-dl post metadata onto the yt-dlp field names used above."""
    entry: dict[str, Any] = {
        "upload_date": str(meta.get("date") or "")[:10].replace("-", "")
    }

    match platform:
        case Platform.TIKTOK:
            author, music = _dict(meta.get("author")), _dict(meta.get("music"))
            handle = author.get("uniqueId") or meta.get("user")

            entry |= {
                "uploader": author.get("nickname") or handle,
                "uploader_url": (
                    f"https://www.tiktok.com/@{handle}" if handle else None
                ),
                "view_count": _dict(meta.get("stats")).get("playCount"),
                # Country code of the upload
                "location": meta.get("locationCreated"),
                "track": music.get("title"),
                "artist": music.get("authorName"),
                "track_url": _tiktok_music_url(music),
            }
        case Platform.INSTAGRAM:
            entry |= {
                "uploader": meta.get("fullname") or meta.get("username"),
                "channel": meta.get("username"),
                "location": meta.get("location_name"),
            }
        case Platform.TWITTER:
            author = _dict(meta.get("author"))
            handle = author.get("name")

            entry |= {
                "uploader": author.get("nick") or handle,
                "uploader_url": f"https://x.com/{handle}" if handle else None,
                # 0 means "not reported"
                "view_count": meta.get("view_count") or None,
            }
        case Platform.REDDIT:
            entry |= {"uploader": meta.get("author")}
        case Platform.FACEBOOK:
            entry |= {
                "uploader": meta.get("username"),
                "uploader_id": meta.get("user_id"),
            }

    return entry


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _author(platform: Platform, entry: dict[str, Any]) -> str:
    name = (
        entry.get("uploader")
        or entry.get("channel")
        or entry.get("uploader_id")
    )
    if not name:
        return extractors_settings.ytdlp_missing_value

    url = (
        entry.get("uploader_url")
        or entry.get("channel_url")
        or _profile_url(platform, entry)
    )
    if not url:
        return escape(str(name))

    return f'<a href="{escape(str(url))}">{escape(str(name))}</a>'


def _profile_url(platform: Platform, entry: dict[str, Any]) -> Optional[str]:
    """These extractors return no profile link; the handle or id is enough to
    build one.
    """
    match platform:
        case Platform.INSTAGRAM if entry.get("channel"):
            return f"https://www.instagram.com/{entry['channel']}/"
        case Platform.REDDIT if entry.get("uploader"):
            return f"https://www.reddit.com/user/{entry['uploader']}/"
        case Platform.FACEBOOK if entry.get("uploader_id"):
            return f"https://www.facebook.com/{entry['uploader_id']}"

    return None


def _date(upload_date: Any) -> str:
    if (
        not isinstance(upload_date, str)
        or len(upload_date) != 8
        # yt-dlp gives the date as YYYYMMDD
    ):
        return extractors_settings.ytdlp_missing_value

    return f"{upload_date[6:]}.{upload_date[4:6]}.{upload_date[:4]}"


def _views(count: Any) -> str:
    if not isinstance(count, int):
        return extractors_settings.ytdlp_missing_value

    return f"{count:,}".replace(",", " ")


def _track(entry: dict[str, Any]) -> str:
    track, artist = entry.get("track"), entry.get("artist")
    if not track:
        return extractors_settings.ytdlp_missing_value

    label = escape(f"{track} — {artist}" if artist else str(track))

    if url := entry.get("track_url"):
        return f'<a href="{escape(str(url))}">{label}</a>'

    return label


def _tiktok_music_url(music: dict[str, Any]) -> Optional[str]:
    if not music.get("id"):
        return None

    # TikTok resolves the page by the trailing id
    # the slug is only cosmetic
    slug = re.sub(
        r"[^a-z0-9]+", "-", str(music.get("title") or "").lower()
    ).strip("-")

    return f"https://www.tiktok.com/music/{slug or 'sound'}-{music['id']}"


def _text(value: Any) -> str:
    return (
        escape(str(value))
        if value
        else extractors_settings.ytdlp_missing_value
    )
