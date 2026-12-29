# Standard library imports
from typing import Any, Optional, Protocol


class HelperFile(Protocol):
    size: Optional[int]
    # With the dot
    ext: Optional[str]
    mime_type: Optional[str]
    width: Optional[int]
    height: Optional[int]
    # In seconds
    duration: Optional[float]


class HelperButton(Protocol):
    text: str
    url: Optional[str]


class HelperMessage(Protocol):
    """What the service reads of a Telethon message."""

    id: int
    # Sent by the account itself
    out: bool
    # A Telethon media type, None for plain text
    media: Any
    file: HelperFile
    raw_text: Optional[str]
    reply_to_msg_id: Optional[int]
    buttons: Optional[list[list[HelperButton]]]
    entities: Optional[list[Any]]
    sticker: Any
    gif: Any


class HelperClient(Protocol):
    """What a helper bot is asked through: a connected Telethon client of
    the helper account.
    """

    async def send_message(
        self, entity: str, message: str, *, link_preview: bool
    ) -> HelperMessage: ...

    async def get_messages(
        self, entity: str, *, min_id: int, limit: int
    ) -> list[HelperMessage]: ...

    async def download_media(
        self, message: HelperMessage, *, file: str
    ) -> Optional[str]: ...
