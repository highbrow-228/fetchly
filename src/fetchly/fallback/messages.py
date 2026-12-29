# Standard library imports
import re
from typing import Optional

# Third-party imports
from telethon.extensions import html
from telethon.tl import types

# Local imports
from fetchly.domain.enums import MediaKind
from fetchly.fallback.base import HelperMessage
from fetchly.fallback.config import fallback_settings

# Formatting the Bot API is sure to accept back
# the rest is sent as plain text
_CAPTION_ENTITIES = (
    types.MessageEntityBold,
    types.MessageEntityItalic,
    types.MessageEntityTextUrl,
)


def has_ad_buttons(message: HelperMessage) -> bool:
    """Ads have a link button or a "hide" one; media may have its own, e.g.
    "uncompressed".
    """
    buttons = [button for row in message.buttons or [] for button in row]

    return any(
        button.url or button.text.lower() in fallback_settings.hide_buttons
        for button in buttons
    )


def refusal_text(
    history: list[HelperMessage], question_id: int
) -> Optional[str]:
    """Text of a reply to the link itself that says the media cannot be had."""
    for message in history:
        text = message.raw_text or ""

        if (
            not message.out
            and message.reply_to_msg_id == question_id
            and text.lower().startswith(fallback_settings.refusal_prefixes)
        ):
            return str(text)

    return None


def media_kind(message: HelperMessage) -> Optional[MediaKind]:
    # By the media type
    # `message.photo` is also set for link previews
    if isinstance(message.media, types.MessageMediaPhoto):
        return MediaKind.PHOTO

    if (
        not isinstance(message.media, types.MessageMediaDocument)
        or message.sticker
    ):
        return None

    if message.gif:
        return MediaKind.ANIMATION

    mime = message.file.mime_type or ""
    if mime.startswith("video/"):
        return MediaKind.VIDEO

    return (
        MediaKind.PHOTO
        if mime in ("image/jpeg", "image/png", "image/webp")
        else None
    )


def caption_of(messages: list[HelperMessage], username: str) -> str:
    # Never None
    # the cache treats a missing caption as an outdated entry
    for message in messages:
        # A caption with only the helper's signature ("📎 @bot") is dropped
        if re.sub(r"\W", "", message.raw_text or "").lower() not in (
            "",
            username.lower(),
        ):
            entities = [
                entity
                for entity in message.entities or []
                if isinstance(entity, _CAPTION_ENTITIES)
            ]
            return str(html.unparse(message.raw_text, entities))

    return ""
