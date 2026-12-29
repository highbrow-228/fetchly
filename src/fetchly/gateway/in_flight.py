# Standard library imports
import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

# Third-party imports
from aiogram.types import TelegramObject


class InFlightUpdates:
    """Outer middleware that knows how many updates are being handled, so a
    shutdown can wait for them.
    """

    def __init__(self) -> None:
        self.count = 0
        self._idle = asyncio.Event()
        self._idle.set()

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        self.count += 1
        self._idle.clear()

        try:
            return await handler(event, data)
        finally:
            self.count -= 1
            if self.count == 0:
                self._idle.set()

    async def wait(self, timeout_seconds: float) -> bool:
        """Wait until no update is being handled. False if some still are
        after `timeout_seconds`.
        """
        # The task of an update that has just arrived starts on the next
        # turn of the loop
        await asyncio.sleep(0)

        try:
            async with asyncio.timeout(timeout_seconds):
                await self._idle.wait()
        except TimeoutError:
            return False

        return True
