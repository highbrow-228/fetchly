# Third-party imports
from telethon import TelegramClient
from telethon.sessions import StringSession


def telegram_client(
    session: str, *, api_id: int, api_hash: str
) -> TelegramClient:
    """A client of the helper account that is not connected yet.

    An empty session is an account that has not logged in.
    """
    return TelegramClient(
        StringSession(session),
        api_id,
        api_hash,
        # The answers of the bots are polled
        receive_updates=False,
    )
