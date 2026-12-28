# Standard library imports
import asyncio
from typing import Any, Optional

# Third-party imports
from telethon import TelegramClient
from telethon.errors import RPCError, SessionPasswordNeededError
from telethon.sessions import StringSession

# Local imports
from fetchly.fallback.errors import HelperLoginError
from fetchly.fallback.session_store import HelperSessionStore


class HelperLoginService:
    """Logs the helper account in, in two steps: the phone, then the code.

    The session never leaves the service: it goes straight to the store.
    Both steps must reach the same worker, the client between them is kept
    in memory.
    """

    def __init__(
        self, store: HelperSessionStore, *, api_id: int, api_hash: str
    ) -> None:
        self._store = store
        self._api_id = api_id
        self._api_hash = api_hash
        self._client: Any = None
        self._phone = ""
        # One login at a time, a second one would take over the client
        self._step = asyncio.Lock()

    async def logged_in(self) -> bool:
        return bool(await self._store.load())

    async def send_code(self, phone: str) -> None:
        """Ask Telegram to send a login code to the account.

        Raises HelperLoginError when Telegram refuses the phone or cannot be
        reached. A code asked for earlier stops working.
        """
        async with self._step:
            await self._drop_client()
            client = TelegramClient(
                StringSession(),
                self._api_id,
                self._api_hash,
                receive_updates=False,
            )
            sent = False

            try:
                await client.connect()
                await client.send_code_request(phone)
                sent = True
            except RPCError as error:
                raise HelperLoginError(_reason(error)) from error
            except OSError as error:
                raise HelperLoginError("Telegram is unreachable") from error
            finally:
                # Also on cancellation, nothing else holds this client yet
                if not sent:
                    await client.disconnect()

            self._client = client
            self._phone = phone

    async def confirm(self, code: str, password: Optional[str]) -> str:
        """Finish the login and store the session; returns the account name.

        Raises HelperLoginError when no code was requested, the code is
        empty or wrong, the password is wrong, or the account needs a
        password and none came. The stored session changes only after
        Telegram accepts the login.
        """
        async with self._step:
            if self._client is None:
                raise HelperLoginError("request a code first")

            # Telethon takes an empty code as a request to send a new one
            if not code:
                raise HelperLoginError("the code is empty")

            try:
                try:
                    await self._client.sign_in(self._phone, code)
                except SessionPasswordNeededError:
                    if password is None:
                        raise HelperLoginError(
                            "the account has a two-step password, send it too"
                        ) from None

                    await self._client.sign_in(password=password)

                account = await self._client.get_me()
            except RPCError as error:
                raise HelperLoginError(_reason(error)) from error
            except OSError as error:
                raise HelperLoginError("Telegram is unreachable") from error

            if account is None:
                raise HelperLoginError("Telegram did not accept the login")

            # The client stays if the store fails
            # the same code then finishes the login on the next call
            await self._store.save(self._client.session.save())
            await self._drop_client()

            return str(account.username or account.first_name or account.id)

    async def close(self) -> None:
        async with self._step:
            await self._drop_client()

    async def _drop_client(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
            self._client = None


def _reason(error: RPCError) -> str:
    # Telethon names its errors after Telegram's codes, like PhoneCodeInvalid
    return type(error).__name__.removesuffix("Error")
