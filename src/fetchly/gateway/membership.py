# Third-party imports
import structlog
from aiogram.types import ChatMemberUpdated

# Local imports
from fetchly.db import ChatRepository
from fetchly.gateway.config import gateway_settings

log = structlog.stdlib.get_logger(__name__)


class MembershipTracker:
    def __init__(self, chats: ChatRepository) -> None:
        self._chats = chats

    async def __call__(self, update: ChatMemberUpdated) -> None:
        active = (
            update.new_chat_member.status
            not in gateway_settings.absent_statuses
        )
        await self._chats.set_active(
            update.chat.id, update.chat.type, active=active
        )
        log.info("chat_membership", chat_id=update.chat.id, active=active)
