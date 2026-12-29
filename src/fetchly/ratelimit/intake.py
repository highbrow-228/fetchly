# Standard library imports
import time
from typing import Optional

# Third-party imports
from redis.asyncio import Redis

# Local imports
from fetchly.ratelimit.config import ratelimit_settings
from fetchly.ratelimit.window import per_window


class IntakeLimiter:
    def __init__(
        self, redis: Redis, user_per_minute: int, chat_per_minute: int
    ) -> None:
        self._redis = redis
        window = ratelimit_settings.intake_window_seconds
        self._limits = {
            "user": per_window(user_per_minute, window, unit_seconds=60),
            "chat": per_window(chat_per_minute, window, unit_seconds=60),
        }

    async def exceeded(self, user_id: int, chat_id: int) -> Optional[str]:
        """Count one download. Returns the scope that hit its limit, if any."""
        window = int(time.time()) // ratelimit_settings.intake_window_seconds

        for scope, subject in (("user", user_id), ("chat", chat_id)):
            key = f"fetchly:rl:{scope}:{subject}:{window}"

            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, ratelimit_settings.intake_window_seconds)
                count, _ = await pipe.execute()

            if int(count) > self._limits[scope]:
                return scope

        return None
