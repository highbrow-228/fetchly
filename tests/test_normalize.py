# Standard library imports
from datetime import UTC, datetime

# Third-party imports
import pytest
from aiogram.types import Chat, Message, MessageEntity

# Local imports
from fetchly.gateway.entities import message_links
from fetchly.links import parse_link


@pytest.mark.parametrize("raw", ["https://[abc", "[abc"])
def test_malformed_url_is_not_a_link(raw: str) -> None:
    assert parse_link(raw) is None


def test_malformed_url_does_not_hide_the_other_link_of_the_message() -> None:
    message = Message(
        message_id=7,
        date=datetime(2026, 1, 2, tzinfo=UTC),
        chat=Chat(id=-1001, type="supergroup"),
        text="one two",
        entities=[
            MessageEntity(
                type="text_link", offset=0, length=3, url="https://[abc"
            ),
            MessageEntity(
                type="text_link",
                offset=4,
                length=3,
                url="https://youtu.be/dQw4w9WgXcQ",
            ),
        ],
    )

    links = message_links(message, limit=5)

    assert [link.url for link in links] == [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    ]
