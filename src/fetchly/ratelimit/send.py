# Standard library imports
import asyncio
import time

# Third-party imports
from redis.asyncio import Redis

# Local imports
from fetchly.ratelimit.config import ratelimit_settings
from fetchly.ratelimit.window import per_window


class SendLimiter:
    def __init__(
        self, redis: Redis, chat_per_minute: int, global_per_second: int
    ) -> None:
        self._redis = redis
        self._chat_limit = per_window(
            chat_per_minute,
            ratelimit_settings.send_chat_window_seconds,
            unit_seconds=60,
        )
        self._global_limit = per_window(
            global_per_second,
            ratelimit_settings.send_global_window_seconds,
            unit_seconds=1,
        )

    async def acquire(self, chat_id: int, messages: int) -> None:
        """Wait until `messages` more messages fit into both limits."""
        await self._wait(
            f"fetchly:send:chat:{chat_id}",
            ratelimit_settings.send_chat_window_seconds,
            self._chat_limit,
            messages,
        )
        await self._wait(
            "fetchly:send:global",
            ratelimit_settings.send_global_window_seconds,
            self._global_limit,
            messages,
        )

    async def _wait(
        self, prefix: str, window: int, limit: int, cost: int
    ) -> None:
        while True:
            now = time.time()
            slot = int(now) // window
            key = f"{prefix}:{slot}"

            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incrby(key, cost)
                pipe.expire(key, window * 2)
                used, _ = await pipe.execute()

            # An album larger than the limit goes alone in an empty window
            # otherwise it would wait forever
            if int(used) <= limit or int(used) == cost:
                return

            await self._redis.decrby(key, cost)
            await asyncio.sleep((slot + 1) * window - now)
