# Standard library imports
import asyncio
from collections.abc import Callable
from typing import Optional

# Third-party imports
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

# Local imports
from fetchly.cache import FileIdCache
from fetchly.cache.models import CachedItem, CachedMedia
from fetchly.db import MediaRepository
from fetchly.extractors.enums import MediaKind
from fetchly.links.enums import Platform
from fetchly.ratelimit import IntakeLimiter, PlatformPauser, SendLimiter

pytestmark = pytest.mark.integration

_LINK = "https://www.tiktok.com/@user/video/7412345678901234567"
_MEDIA = CachedMedia(
    items=[
        CachedItem(kind=MediaKind.PHOTO, file_id="photo-id"),
        CachedItem(kind=MediaKind.VIDEO, file_id="video-id"),
    ],
    caption="<b>caption</b>",
)


def test_cached_media_survives_the_loss_of_redis_and_is_forgotten_on_request(
    make_redis: Callable[[], Redis], make_engine: Callable[[], AsyncEngine]
) -> None:
    async def scenario() -> list[Optional[CachedMedia]]:
        redis, engine = make_redis(), make_engine()
        cache = FileIdCache(
            redis, MediaRepository(async_sessionmaker(engine)), ttl_seconds=60
        )

        try:
            missing = await cache.get(_LINK)
            await cache.put(
                _LINK, Platform.TIKTOK, "7412", _MEDIA.items, _MEDIA.caption
            )
            hot = await cache.get(_LINK)
            await redis.flushdb()
            from_postgres = await cache.get(_LINK)
            await cache.forget(_LINK)

            return [missing, hot, from_postgres, await cache.get(_LINK)]
        finally:
            await redis.aclose()
            await engine.dispose()

    assert asyncio.run(scenario()) == [None, _MEDIA, _MEDIA, None]


def test_second_link_to_the_same_media_is_cached_under_its_own_address(
    make_redis: Callable[[], Redis], make_engine: Callable[[], AsyncEngine]
) -> None:
    short = "https://vm.tiktok.com/ZMabc123"

    async def scenario() -> list[Optional[CachedMedia]]:
        redis, engine = make_redis(), make_engine()
        cache = FileIdCache(
            redis, MediaRepository(async_sessionmaker(engine)), ttl_seconds=60
        )

        try:
            for link in (_LINK, short):
                await cache.put(
                    link, Platform.TIKTOK, "7412", _MEDIA.items, None
                )

            await redis.flushdb()
            # Rows without a caption are downloaded again to get one
            without_caption = await cache.get(short)
            await cache.put(
                short, Platform.TIKTOK, "7412", _MEDIA.items, _MEDIA.caption
            )
            await redis.flushdb()

            return [without_caption, await cache.get(_LINK)]
        finally:
            await redis.aclose()
            await engine.dispose()

    assert asyncio.run(scenario()) == [None, _MEDIA]


def test_link_over_the_limit_of_a_user_is_refused(
    make_redis: Callable[[], Redis],
) -> None:
    async def scenario() -> list[Optional[str]]:
        redis = make_redis()
        limiter = IntakeLimiter(redis, user_per_minute=2, chat_per_minute=2)

        try:
            return [
                await limiter.exceeded(1002, -1001),
                await limiter.exceeded(1002, -1001),
                await limiter.exceeded(1002, -1001),
                # Another user of the same chat
                # the refused link above did not count against the chat
                await limiter.exceeded(1003, -1001),
            ]
        finally:
            await redis.aclose()

    assert asyncio.run(scenario()) == [None, None, "user", "chat"]


def test_send_within_the_limits_does_not_wait_and_is_counted(
    make_redis: Callable[[], Redis],
) -> None:
    async def scenario() -> list[str]:
        redis = make_redis()
        limiter = SendLimiter(redis, chat_per_minute=20, global_per_second=25)

        try:
            async with asyncio.timeout(1):
                await limiter.acquire(-1001, 10)

            counters = await redis.keys("fetchly:send:*")

            return sorted(
                [await redis.get(counter) or "" for counter in counters]
            )
        finally:
            await redis.aclose()

    # One counter of the chat, one of the whole bot
    assert asyncio.run(scenario()) == ["10", "10"]


def test_blocked_platform_is_paused_longer_every_time(
    make_redis: Callable[[], Redis],
) -> None:
    async def scenario() -> tuple[list[bool], list[int]]:
        redis = make_redis()
        pauser = PlatformPauser(redis, base_seconds=1, max_seconds=3)
        paused, seconds = [await pauser.is_paused(Platform.TIKTOK)], []

        try:
            for _ in range(3):
                seconds.append(await pauser.block(Platform.TIKTOK))
                paused.append(await pauser.is_paused(Platform.TIKTOK))
                await redis.delete("fetchly:pause:tiktok")

            await pauser.succeeded(Platform.TIKTOK)
            seconds.append(await pauser.block(Platform.TIKTOK))
            paused.append(await pauser.is_paused(Platform.INSTAGRAM))

            return paused, seconds
        finally:
            await redis.aclose()

    # 1, 2, then the ceiling of 3 instead of 4; a success starts over
    assert asyncio.run(scenario()) == (
        [False, True, True, True, False],
        [1, 2, 3, 1],
    )
