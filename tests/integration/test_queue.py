# Standard library imports
import asyncio
from collections.abc import Callable
from typing import Optional

# Third-party imports
import pytest
from redis.asyncio import Redis

# Local imports
from fetchly.domain.enums import Platform
from fetchly.queue import JobQueue, MessageTracker
from fetchly.queue.models import Delivery, Job

pytestmark = pytest.mark.integration


def _job(message_id: int = 7) -> Job:
    return Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=message_id,
        platform=Platform.TIKTOK,
        url="https://www.tiktok.com/@user/video/7412345678901234567",
    )


def _queue(
    redis: Redis, consumer: str, claim_idle_ms: int = 60_000
) -> JobQueue:
    return JobQueue(redis, consumer, claim_idle_ms=claim_idle_ms, block_ms=100)


def test_acknowledged_job_leaves_the_queue(
    make_redis: Callable[[], Redis],
) -> None:
    job = _job()

    async def scenario() -> tuple[Optional[Delivery], int, Optional[Delivery]]:
        redis = make_redis()
        queue = _queue(redis, "worker-1")

        try:
            await queue.ensure_group()
            # A second start of the service finds the group in place
            await queue.ensure_group()
            await queue.enqueue_many([job])
            delivery = await queue.next()
            assert delivery is not None
            await queue.ack(delivery)

            return delivery, await queue.length(), await queue.next()
        finally:
            await redis.aclose()

    delivery, length, after = asyncio.run(scenario())

    assert delivery is not None
    assert (delivery.job, delivery.deliveries, delivery.attempt) == (job, 1, 1)
    assert (length, after) == (0, None)


def test_jobs_of_one_message_come_out_in_the_order_they_went_in(
    make_redis: Callable[[], Redis],
) -> None:
    jobs = [_job(message_id) for message_id in (1, 2, 3)]

    async def scenario() -> list[Optional[Job]]:
        redis = make_redis()
        queue = _queue(redis, "worker-1")

        try:
            await queue.ensure_group()
            await queue.enqueue_many(jobs)
            taken = [await queue.next() for _ in jobs]

            return [delivery.job if delivery else None for delivery in taken]
        finally:
            await redis.aclose()

    assert asyncio.run(scenario()) == jobs


def test_retried_job_comes_back_after_its_delay_as_the_next_attempt(
    make_redis: Callable[[], Redis],
) -> None:
    job = _job()

    async def scenario() -> tuple[int, Optional[Delivery], Optional[Delivery]]:
        redis = make_redis()
        queue = _queue(redis, "worker-1")

        try:
            await queue.ensure_group()
            await queue.enqueue_many([job])
            first = await queue.next()
            assert first is not None
            await queue.retry(first, 0.3)
            waiting = await queue.length()
            too_early = await queue.next()
            await asyncio.sleep(0.4)

            return waiting, too_early, await queue.next()
        finally:
            await redis.aclose()

    waiting, too_early, second = asyncio.run(scenario())

    assert (waiting, too_early) == (1, None)
    assert second is not None
    assert (second.job.id, second.attempt) == (job.id, 2)


def test_job_of_a_silent_worker_goes_to_another_one(
    make_redis: Callable[[], Redis],
) -> None:
    job = _job()

    async def scenario() -> tuple[Optional[Delivery], Optional[Delivery]]:
        redis = make_redis()
        dead = _queue(redis, "worker-dead", claim_idle_ms=200)
        alive = _queue(redis, "worker-alive", claim_idle_ms=200)

        try:
            await dead.ensure_group()
            await dead.enqueue_many([job])
            assert await dead.next() is not None
            too_early = await alive.next()
            await asyncio.sleep(0.3)

            return too_early, await alive.next()
        finally:
            await redis.aclose()

    too_early, claimed = asyncio.run(scenario())

    assert too_early is None
    assert claimed is not None
    # The second delivery of the first try counts as the second attempt
    assert (claimed.job, claimed.deliveries, claimed.attempt) == (job, 2, 2)


def test_heartbeat_keeps_the_job_with_its_worker(
    make_redis: Callable[[], Redis],
) -> None:
    async def scenario() -> Optional[Delivery]:
        redis = make_redis()
        busy = _queue(redis, "worker-busy", claim_idle_ms=300)
        other = _queue(redis, "worker-other", claim_idle_ms=300)

        try:
            await busy.ensure_group()
            await busy.enqueue_many([_job()])
            delivery = await busy.next()
            assert delivery is not None

            for _ in range(3):
                await asyncio.sleep(0.15)
                await busy.heartbeat(delivery)

            return await other.next()
        finally:
            await redis.aclose()

    assert asyncio.run(scenario()) is None


def test_buried_job_is_in_the_dead_stream_and_not_in_the_queue(
    make_redis: Callable[[], Redis],
) -> None:
    async def scenario() -> tuple[int, int]:
        redis = make_redis()
        queue = _queue(redis, "worker-1")

        try:
            await queue.ensure_group()
            await queue.enqueue_many([_job()])
            delivery = await queue.next()
            assert delivery is not None
            await queue.bury(delivery)

            return await queue.length(), await queue.dead_length()
        finally:
            await redis.aclose()

    assert asyncio.run(scenario()) == (0, 1)


def test_entry_that_is_not_a_job_goes_to_the_dead_stream(
    make_redis: Callable[[], Redis],
) -> None:
    async def scenario() -> tuple[Optional[Delivery], int, int]:
        redis = make_redis()
        queue = _queue(redis, "worker-1")

        try:
            await queue.ensure_group()
            await redis.xadd("fetchly:jobs", {"garbage": "1"})

            return (
                await queue.next(),
                await queue.length(),
                await queue.dead_length(),
            )
        finally:
            await redis.aclose()

    assert asyncio.run(scenario()) == (None, 0, 1)


def test_entry_queued_before_jobs_had_ids_is_still_read(
    make_redis: Callable[[], Redis],
) -> None:
    async def scenario() -> Optional[Delivery]:
        redis = make_redis()
        queue = _queue(redis, "worker-1")

        try:
            await queue.ensure_group()
            await redis.xadd(
                "fetchly:jobs",
                {
                    "chat_id": "-1001",
                    "chat_type": "supergroup",
                    "message_id": "7",
                    "platform": "tiktok",
                    "url": "https://www.tiktok.com/@user/video/1",
                    "attempt": "1",
                },
            )

            return await queue.next()
        finally:
            await redis.aclose()

    delivery = asyncio.run(scenario())

    assert delivery is not None
    assert (delivery.job.message_id, delivery.job.queued_at) == (7, None)
    assert delivery.job.id


def test_reaction_is_due_when_the_last_link_of_a_message_is_done(
    make_redis: Callable[[], Redis],
) -> None:
    async def scenario() -> list[Optional[bool]]:
        redis = make_redis()
        tracker = MessageTracker(redis, ttl_seconds=60)

        try:
            await tracker.begin(-1001, 7, 2)

            return [
                await tracker.finish(-1001, 7, failed=True),
                await tracker.finish(-1001, 7, failed=False),
            ]
        finally:
            await redis.aclose()

    # Still one link in work, then done with a failure among them
    assert asyncio.run(scenario()) == [None, True]


def test_dead_stream_drops_its_oldest_entries_past_the_limit(
    make_redis: Callable[[], Redis], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "fetchly.queue.streams.queue_settings.dead_max_length", 10
    )

    async def scenario() -> tuple[int, int]:
        redis = make_redis()
        queue = _queue(redis, "worker-1")

        try:
            await queue.ensure_group()
            await queue.enqueue_many([_job(number) for number in range(300)])

            for _ in range(300):
                delivery = await queue.next()
                assert delivery is not None
                await queue.bury(delivery)

            return await queue.length(), await queue.dead_length()
        finally:
            await redis.aclose()

    waiting, dead = asyncio.run(scenario())

    assert waiting == 0
    # Redis trims by whole nodes of 100 entries, so not down to 10 exactly
    assert 10 <= dead <= 110
