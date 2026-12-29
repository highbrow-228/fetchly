# Third-party imports
from redis.asyncio import Redis

# Local imports
from fetchly.fallback.config import fallback_settings


class HelperSessionStore:
    """Keeps the session of the account that writes to the helper bots.

    The session gives full access to that account. It lives in Redis, where
    a login through the API puts it. The HELPER_SESSION variable is read
    when Redis has none.
    """

    def __init__(self, redis: Redis, fallback: str) -> None:
        self._redis = redis
        self._fallback = fallback

    async def load(self) -> str:
        """The session, or an empty string when nobody has logged in."""
        return str(
            await self._redis.get(fallback_settings.session_key)
            or self._fallback
        )

    async def save(self, session: str) -> None:
        await self._redis.set(fallback_settings.session_key, session)
