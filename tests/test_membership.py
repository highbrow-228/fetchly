# Standard library imports
import asyncio

# Third-party imports
import pytest
from aiogram.types import ChatMemberUpdated

# Local imports
from fetchly.gateway.membership import MembershipTracker


class FakeChats:
    def __init__(self) -> None:
        self.saved: list[tuple[int, str, bool]] = []

    async def set_active(
        self, chat_id: int, chat_type: str, *, active: bool
    ) -> None:
        self.saved.append((chat_id, chat_type, active))


@pytest.mark.parametrize(
    ("before", "after", "active"),
    [
        ({"status": "left"}, {"status": "member"}, True),
        ({"status": "member"}, {"status": "left"}, False),
        (
            {"status": "member"},
            {"status": "kicked", "until_date": 0},
            False,
        ),
    ],
    ids=["added", "left", "kicked"],
)
def test_chat_is_active_only_while_the_bot_is_in_it(
    before: dict[str, object], after: dict[str, object], active: bool
) -> None:
    bot = {"id": 123456, "is_bot": True, "first_name": "Bot"}
    chats = FakeChats()
    update = ChatMemberUpdated.model_validate(
        {
            "chat": {"id": -1001, "type": "supergroup"},
            "from": {"id": 1002, "is_bot": False, "first_name": "User"},
            "date": 1767323045,
            "old_chat_member": {"user": bot, **before},
            "new_chat_member": {"user": bot, **after},
        }
    )

    asyncio.run(MembershipTracker(chats)(update))

    assert chats.saved == [(-1001, "supergroup", active)]
