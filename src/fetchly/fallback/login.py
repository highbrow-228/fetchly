"""Interactive login of the account that writes to the helper bot; prints HELPER_SESSION."""

import asyncio

from telethon import TelegramClient
from telethon.sessions import StringSession

from fetchly.config import Settings


async def login(settings: Settings) -> None:
    client = TelegramClient(
        StringSession(), settings.telegram_api_id, settings.telegram_api_hash, receive_updates=False
    )

    await client.start()  # asks for the phone, the code and the 2FA password

    try:
        print(
            "\nДодайте цей рядок у .env і нікому не показуйте: він дає повний доступ до акаунта.\n"
        )
        print(f"HELPER_SESSION={client.session.save()}")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(login(Settings()))
