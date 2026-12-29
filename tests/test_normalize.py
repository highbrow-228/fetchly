# Standard library imports
from datetime import UTC, datetime
from typing import Optional

# Third-party imports
import pytest
from aiogram.types import Chat, Message, MessageEntity

# Local imports
from fetchly.gateway.entities import message_links
from fetchly.links import parse_link


def _url(raw: str) -> Optional[str]:
    link = parse_link(raw)

    return link.url if link else None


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


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL1",
        "https://youtu.be/dQw4w9WgXcQ?si=abc",
        "https://youtube.com/shorts/dQw4w9WgXcQ",
        "https://youtube.com/live/dQw4w9WgXcQ",
        "https://youtube.com/embed/dQw4w9WgXcQ",
    ],
)
def test_youtube_link_of_any_form_becomes_the_watch_page(raw: str) -> None:
    assert _url(raw) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://youtu.be/a", "https://www.youtube.com/watch?v=a"),
        (
            "https://youtu.be/a_B-9defghijklmnopqrst",
            "https://www.youtube.com/watch?v=a_B-9defghijklmnopqrst",
        ),
    ],
    ids=["one character", "long, with underscore and hyphen"],
)
def test_youtube_id_may_have_any_length(raw: str, expected: str) -> None:
    assert _url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        # Decodes to "a&list=PL1"
        "https://youtube.com/watch?v=a%26list%3DPL1",
        # Decodes to a good id and a line break
        "https://youtube.com/watch?v=dQw4w9WgXcQ%0A",
        # The last letter is not a Latin one
        "https://youtube.com/watch?v=dQw4w9WgXcї",
        "https://youtu.be/a%26list%3DPL1",
        "https://youtube.com/shorts/a%26list%3DPL1",
        "https://youtube.com/live/a%26list%3DPL1",
        "https://youtube.com/embed/a%26list%3DPL1",
    ],
)
def test_youtube_id_with_a_foreign_character_is_not_a_link(raw: str) -> None:
    assert parse_link(raw) is None
