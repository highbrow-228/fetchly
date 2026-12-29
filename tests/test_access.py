# Standard library imports
import asyncio
from typing import Any, Optional

# Third-party imports
import pytest
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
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
from structlog.testing import capture_logs

# Local imports
from fetchly.gateway.access import ChatAccess
from fetchly.gateway.config import GatewaySettings

_CHAT = -1001
_OWNER = 1001
_TRUSTED = 1002
_USER = User(id=_OWNER, is_bot=False, first_name="User")
_REQUEST = GetChatMember(chat_id=_CHAT, user_id=_OWNER)
_UNKNOWN_USER = TelegramBadRequest(_REQUEST, "user not found")
_BOT_KICKED = TelegramForbiddenError(_REQUEST, "bot was kicked")
_NO_NETWORK = TelegramNetworkError(_REQUEST, "timeout")
_SERVER_ERROR = TelegramServerError(_REQUEST, "Bad Gateway")
_TOO_MANY_REQUESTS = TelegramRetryAfter(_REQUEST, "flood", retry_after=5)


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
        (_BOT_KICKED, False),
    ],
    ids=["present", "left", "unknown to Telegram", "bot kicked"],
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


def test_chat_opens_as_soon_as_telegram_answers_again() -> None:
    bot = FakeBot({_OWNER: _NO_NETWORK})
    access = _access(bot, FakeRedis())
    asyncio.run(access.allows(_CHAT))

    bot.members[_OWNER] = ChatMemberMember(user=_USER)

    # A network error says nothing about the owner
    assert asyncio.run(access.allows(_CHAT)) is True


@pytest.mark.parametrize(
    "failure",
    [_NO_NETWORK, _SERVER_ERROR, _TOO_MANY_REQUESTS],
    ids=["network", "server error", "too many requests"],
)
def test_failure_of_telegram_closes_the_chat_for_one_message_only(
    failure: TelegramAPIError,
) -> None:
    bot, redis = FakeBot({_OWNER: failure}), FakeRedis()
    access = _access(bot, redis)

    with capture_logs() as logs:
        first = asyncio.run(access.allows(_CHAT))
    second = asyncio.run(access.allows(_CHAT))

    assert (first, second) == (False, False)
    assert bot.requests == 2
    assert redis.lifetimes == []
    assert logs == [
        {
            "event": "presence_unknown",
            "log_level": "warning",
            "chat_id": -1001,
        }
    ]


# Both orders, the failure may come before or after the answer
@pytest.mark.parametrize(
    ("owner", "trusted"),
    [
        (_NO_NETWORK, ChatMemberMember(user=_USER)),
        (ChatMemberMember(user=_USER), _NO_NETWORK),
    ],
    ids=["owner unanswered", "other unanswered"],
)
def test_present_user_opens_the_chat_when_the_other_is_unanswered(
    owner: Any, trusted: Any
) -> None:
    bot, redis = FakeBot({_OWNER: owner, _TRUSTED: trusted}), FakeRedis()
    access = _access(bot, redis)
    first = asyncio.run(access.allows(_CHAT))

    # Only a remembered answer keeps the chat open from here
    bot.members[_OWNER] = _NO_NETWORK
    bot.members[_TRUSTED] = _NO_NETWORK

    assert first is True
    assert asyncio.run(access.allows(_CHAT)) is True


@pytest.mark.parametrize(
    ("owner", "trusted"),
    [
        (_NO_NETWORK, ChatMemberLeft(user=_USER)),
        (ChatMemberLeft(user=_USER), _NO_NETWORK),
        (_NO_NETWORK, _UNKNOWN_USER),
    ],
    ids=["other left", "owner left", "other unknown to Telegram"],
)
def test_absence_is_not_remembered_while_one_user_is_unanswered(
    owner: Any, trusted: Any
) -> None:
    bot, redis = FakeBot({_OWNER: owner, _TRUSTED: trusted}), FakeRedis()

    assert asyncio.run(_access(bot, redis).allows(_CHAT)) is False
    assert redis.lifetimes == []
