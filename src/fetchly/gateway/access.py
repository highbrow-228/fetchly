# Standard library imports
from typing import Optional

# Third-party imports
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatMemberRestricted
from redis.asyncio import Redis

# Local imports
from fetchly.gateway.config import gateway_settings


class ChatAccess:
    """Decides whether the bot works in a chat.

    With a list of allowed chats, only those chats (or every chat for `*`).
    Without one, only chats that have at least one trusted user as a member.
    """

    def __init__(
        self,
        bot: Bot,
        redis: Redis,
        *,
        allowed_chats: Optional[frozenset[int]],
        trusted_users: frozenset[int],
    ) -> None:
        self._bot = bot
        self._redis = redis
        self._allowed_chats = allowed_chats
        self._trusted_users = trusted_users

    async def allows(self, chat_id: int) -> bool:
        if self._allowed_chats is None:
            return True

        if self._allowed_chats:
            return chat_id in self._allowed_chats

        key = f"fetchly:access:{chat_id}"
        remembered = await self._redis.get(key)
        if remembered is not None:
            return bool(int(remembered))

        present = await self._has_trusted_user(chat_id)
        await self._redis.set(
            key, int(present), ex=gateway_settings.presence_ttl_seconds
        )

        return present

    async def _has_trusted_user(self, chat_id: int) -> bool:
        for user_id in self._trusted_users:
            try:
                member = await self._bot.get_chat_member(chat_id, user_id)
            except (
                TelegramAPIError
                # Telegram does not know this user in this chat
            ):
                continue

            if isinstance(member, ChatMemberRestricted):
                if member.is_member:
                    return True
            elif member.status not in gateway_settings.absent_statuses:
                return True

        return False
