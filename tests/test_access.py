# Standard library imports
import asyncio
from typing import Any, Optional

# Third-party imports
import pytest
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramNetworkError,
)
from aiogram.methods import GetChatMember
from aiogram.types import (
    ChatMemberBanned,
    ChatMemberLeft,
    ChatMemberMember,
    ChatMemberOwner,
    ChatMemberRestricted,
    User,
)

# Local imports
from fetchly.gateway.access import ChatAccess
from fetchly.gateway.config import GatewaySettings

_CHAT = -1001
_OWNER = 1001
_TRUSTED = 1002
_USER = User(id=_OWNER, is_bot=False, first_name="User")
_REQUEST = GetChatMember(chat_id=_CHAT, user_id=_OWNER)
_UNKNOWN_USER = TelegramBadRequest(_REQUEST, "user not found")
_NO_NETWORK = TelegramNetworkError(_REQUEST, "timeout")


class FakeRedis:
    def __init__(self) -> None:
        self._values: dict[str, str] = {}
        self.lifetimes: list[Optional[int]] = []

    async def get(self, name: str) -> Optional[str]:
        return self._values.get(name)

    async def set(
        self, name: str, value: Any, *, ex: Optional[int] = None
    ) -> bool:
        self._values[name] = str(value)
        self.lifetimes.append(ex)

        return True


class FakeBot:
    """Answers per user, an error is raised."""

    def __init__(self, members: dict[int, Any]) -> None:
        self.members = members
        self.requests = 0

    async def get_chat_member(self, chat_id: int, user_id: int) -> Any:
        self.requests += 1
        answer = self.members[user_id]
        if isinstance(answer, TelegramAPIError):
            raise answer

        return answer


def _access(
    bot: FakeBot,
    redis: FakeRedis,
    allowed_chats: Optional[frozenset[int]] = frozenset(),
) -> ChatAccess:
    return ChatAccess(
        bot,
        redis,
        allowed_chats=allowed_chats,
        trusted_users=frozenset(bot.members),
    )


def _restricted(*, is_member: bool) -> ChatMemberRestricted:
    rights = {
        name: False
        for name in ChatMemberRestricted.model_fields
        if name.startswith("can_")
    }

    return ChatMemberRestricted(
        user=_USER, is_member=is_member, until_date=0, **rights
    )


@pytest.mark.parametrize(
    ("allowed_chats", "expected"),
    [
        (None, True),
        (frozenset({_CHAT}), True),
        (frozenset({-1002}), False),
    ],
    ids=["every chat", "listed", "not listed"],
)
def test_configured_chats_decide_without_asking_telegram(
    allowed_chats: Optional[frozenset[int]], expected: bool
) -> None:
    # The owner says the opposite of a list without this chat
    bot = FakeBot({_OWNER: ChatMemberMember(user=_USER)})
    access = _access(bot, FakeRedis(), allowed_chats)

    assert asyncio.run(access.allows(_CHAT)) is expected
    assert bot.requests == 0


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (ChatMemberMember(user=_USER), True),
        (ChatMemberOwner(user=_USER, is_anonymous=False), True),
        (_restricted(is_member=True), True),
        (_restricted(is_member=False), False),
        (ChatMemberLeft(user=_USER), False),
        (ChatMemberBanned(user=_USER, until_date=0), False),
        (_UNKNOWN_USER, False),
        (_NO_NETWORK, False),
    ],
    ids=[
        "member",
        "creator",
        "restricted inside",
        "restricted outside",
        "left",
        "kicked",
        "unknown to Telegram",
        "Telegram is down",
    ],
)
def test_without_a_list_the_chat_needs_the_owner_in_it(
    member: Any, expected: bool
) -> None:
    access = _access(FakeBot({_OWNER: member}), FakeRedis())

    assert asyncio.run(access.allows(_CHAT)) is expected


@pytest.mark.parametrize(
    "owner",
    [ChatMemberLeft(user=_USER), _UNKNOWN_USER],
    ids=["left", "unknown to Telegram"],
)
def test_another_trusted_user_opens_the_chat_without_the_owner(
    owner: Any,
) -> None:
    bot = FakeBot({_OWNER: owner, _TRUSTED: ChatMemberMember(user=_USER)})

    assert asyncio.run(_access(bot, FakeRedis()).allows(_CHAT)) is True


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        (ChatMemberMember(user=_USER), True),
        (ChatMemberLeft(user=_USER), False),
        (_UNKNOWN_USER, False),
    ],
    ids=["present", "left", "unknown to Telegram"],
)
def test_answer_is_remembered_for_the_configured_time(
    monkeypatch: pytest.MonkeyPatch, member: Any, expected: bool
) -> None:
    monkeypatch.setattr(
        "fetchly.gateway.access.gateway_settings",
        GatewaySettings(presence_ttl_seconds=30),
    )
    bot, redis = FakeBot({_OWNER: member}), FakeRedis()
    access = _access(bot, redis)

    first = asyncio.run(access.allows(_CHAT))
    second = asyncio.run(access.allows(_CHAT))

    assert (first, second) == (expected, expected)
    assert bot.requests == 1
    assert redis.lifetimes == [30]


def test_answer_for_one_chat_is_not_used_for_another() -> None:
    bot = FakeBot({_OWNER: ChatMemberMember(user=_USER)})
    access = _access(bot, FakeRedis())
    asyncio.run(access.allows(_CHAT))

    bot.members[_OWNER] = ChatMemberLeft(user=_USER)

    assert asyncio.run(access.allows(-1002)) is False
