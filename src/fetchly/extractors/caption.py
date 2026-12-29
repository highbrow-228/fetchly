# Standard library imports
from html import escape
from typing import Any

# Local imports
from fetchly.domain.enums import Platform
from fetchly.extractors.config import extractors_settings
from fetchly.platforms.registry import PROFILES


def build_caption(platform: Platform, entry: dict[str, Any]) -> str:
    """Telegram HTML built from one yt-dlp metadata entry."""
    lines = [
        f"👤 {_author(platform, entry)}",
        f"📅 {_date(entry.get('upload_date'))}",
        f"👁️ {_views(entry.get('view_count'))}",
        f"🌍 {_text(entry.get('location'))}",
    ]

    if PROFILES[platform].caption_has_track:
        lines.append(f"🎵 {_track(entry)}")

    return "\n".join(lines)


def from_gallery_dl(
    platform: Platform, meta: dict[str, Any]
) -> dict[str, Any]:
    """Maps gallery-dl post metadata onto the yt-dlp field names used above."""
    return {
        "upload_date": str(meta.get("date") or "")[:10].replace("-", "")
    } | PROFILES[platform].gallery_dl_fields(meta)


def _author(platform: Platform, entry: dict[str, Any]) -> str:
    name = (
        entry.get("uploader")
        or entry.get("channel")
        or entry.get("uploader_id")
    )
    if not name:
        return _missing()

    url = (
        entry.get("uploader_url")
        or entry.get("channel_url")
        or PROFILES[platform].profile_url(entry)
    )
    if not url:
        return escape(str(name))

    return f'<a href="{escape(str(url))}">{escape(str(name))}</a>'


def _date(upload_date: Any) -> str:
    if (
        not isinstance(upload_date, str)
        or len(upload_date) != 8
        # yt-dlp gives the date as YYYYMMDD
    ):
        return _missing()

    return f"{upload_date[6:]}.{upload_date[4:6]}.{upload_date[:4]}"


def _views(count: Any) -> str:
    if not isinstance(count, int):
        return _missing()

    return f"{count:,}".replace(",", " ")


def _track(entry: dict[str, Any]) -> str:
    track, artist = entry.get("track"), entry.get("artist")
    if not track:
        return _missing()

    label = escape(f"{track} — {artist}" if artist else str(track))

    if url := entry.get("track_url"):
        return f'<a href="{escape(str(url))}">{label}</a>'

    return label


def _text(value: Any) -> str:
    return escape(str(value)) if value else _missing()


def _missing() -> str:
    # The caption is sent as HTML and the value comes from the settings
    return escape(extractors_settings.ytdlp_missing_value)
