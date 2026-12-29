"""Fakes that several test files share; a fake of one file stays in it"""

# Standard library imports
from typing import Any, Optional

# Local imports
from fetchly.domain.enums import Platform


class OpenAccess:
    async def allows(self, chat_id: int) -> bool:
        return True


class NoLimits:
    async def exceeded(self, user_id: int, chat_id: int) -> Optional[str]:
        return None


class FakeLock:
    async def acquire(self) -> bool:
        return True

    async def release(self) -> None:
        return None


class FakeRedis:
    def lock(self, name: str, timeout: int, blocking_timeout: int) -> FakeLock:
        return FakeLock()


class EmptyCache:
    async def get(self, url: str) -> None:
        return None

    async def put(self, *_: Any) -> None:
        return None


class NeverPaused:
    async def is_paused(self, platform: Platform) -> bool:
        return False

    async def succeeded(self, platform: Platform) -> None:
        return None


class FakeChats:
    async def ensure(self, chat_id: int, chat_type: str) -> None:
        return None


class FakeLoginAlert:
    async def refused(self, platform: Platform) -> None:
        return None

    async def succeeded(self, platform: Platform) -> None:
        return None
