# Standard library imports
import json
import time
from collections.abc import Sequence
from typing import Any, Optional

# Third-party imports
from redis.asyncio import Redis
from redis.exceptions import ResponseError

# Local imports
from fetchly.queue.config import queue_settings
from fetchly.queue.models import Delivery, Job

# Moves the jobs that are due back to the stream
# atomic, so two workers never move the same one
_PROMOTE = """
local due = redis.call(
    'ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, 100
)
for _, member in ipairs(due) do
    redis.call('ZREM', KEYS[1], member)
    local json = string.sub(member, string.find(member, '|', 1, true) + 1)
    local fields = cjson.decode(json)
    local args = {}
    for name, value in pairs(fields) do
        args[#args + 1] = name
        args[#args + 1] = value
    end
    redis.call('XADD', KEYS[2], '*', unpack(args))
end
return #due
"""


class JobQueue:
    def __init__(
        self, redis: Redis, consumer: str, claim_idle_ms: int, block_ms: int
    ) -> None:
        self._redis = redis
        self._consumer = consumer
        self._claim_idle_ms = claim_idle_ms
        self._block_ms = block_ms
        self._promote = redis.register_script(_PROMOTE)

    async def ensure_group(self) -> None:
        try:
            await self._redis.xgroup_create(
                queue_settings.stream,
                queue_settings.group,
                id="0",
                mkstream=True,
            )
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise

    async def enqueue_many(self, jobs: Sequence[Job]) -> None:
        """Queue the jobs, all or none."""
        async with self._redis.pipeline(transaction=True) as pipe:
            for job in jobs:
                pipe.xadd(queue_settings.stream, job.to_fields())

            await pipe.execute()

    async def next(self) -> Optional[Delivery]:
        """Take an abandoned job if there is one, else wait for a new one."""
        await self._promote(
            keys=[queue_settings.delayed, queue_settings.stream],
            args=[time.time()],
        )

        return await self._claim_stale() or await self._read_new()

    async def heartbeat(self, delivery: Delivery) -> None:
        """Reset the idle timer so other workers do not claim a job in
        progress.
        """
        await self._redis.xclaim(
            queue_settings.stream,
            queue_settings.group,
            self._consumer,
            0,
            [delivery.id],
            justid=True,
        )

    async def ack(self, delivery: Delivery) -> None:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.xack(queue_settings.stream, queue_settings.group, delivery.id)
            pipe.xdel(queue_settings.stream, delivery.id)
            await pipe.execute()

    async def retry(self, delivery: Delivery, delay_seconds: float) -> None:
        """Queue the job for its next attempt, not earlier than in
        `delay_seconds`.
        """
        # Counted from the attempt that ran, not from the one queued
        # a job redelivered after a dead worker would repeat a number
        fields = delivery.job.model_copy(
            update={"attempt": delivery.attempt + 1}
        ).to_fields()
        member = f"{delivery.id}|{json.dumps(fields)}"

        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.zadd(
                queue_settings.delayed, {member: time.time() + delay_seconds}
            )
            pipe.xack(queue_settings.stream, queue_settings.group, delivery.id)
            pipe.xdel(queue_settings.stream, delivery.id)
            await pipe.execute()

    async def bury(self, delivery: Delivery) -> None:
        await self._move_to_dead(delivery.id, delivery.job.to_fields())

    async def length(self) -> int:
        return int(await self._redis.xlen(queue_settings.stream)) + int(
            await self._redis.zcard(queue_settings.delayed)
        )

    async def dead_length(self) -> int:
        return await self._redis.xlen(queue_settings.dead_stream)

    async def _move_to_dead(
        self, entry_id: str, fields: dict[Any, Any]
    ) -> None:
        """Add the fields to the dead stream and remove the original entry,
        atomically. The oldest dead entries make room for the new one.
        """
        async with self._redis.pipeline(transaction=True) as pipe:
            # About, not exactly: Redis trims whole nodes, which is cheap
            pipe.xadd(
                queue_settings.dead_stream,
                fields,
                maxlen=queue_settings.dead_max_length,
                approximate=True,
            )
            pipe.xack(queue_settings.stream, queue_settings.group, entry_id)
            pipe.xdel(queue_settings.stream, entry_id)
            await pipe.execute()

    async def _read_new(self) -> Optional[Delivery]:
        reply: Any = await self._redis.xreadgroup(
            queue_settings.group,
            self._consumer,
            {queue_settings.stream: ">"},
            count=1,
            block=self._block_ms,
        )

        if not reply:
            return None

        # RESP2 returns [[stream, entries]]
        # RESP3 returns a dict of stream to entries
        entries = (
            next(iter(reply.values()))
            if isinstance(reply, dict)
            else reply[0][1]
        )
        entry_id, fields = entries[0]
        job = await self._parse(str(entry_id), fields)

        return (
            Delivery(id=str(entry_id), job=job, deliveries=1) if job else None
        )

    async def _claim_stale(self) -> Optional[Delivery]:
        reply = await self._redis.xautoclaim(
            queue_settings.stream,
            queue_settings.group,
            self._consumer,
            min_idle_time=self._claim_idle_ms,
            count=1,
        )

        for entry_id, fields in reply[1]:
            # Entries deleted from the stream come back empty
            if not fields:
                continue

            if job := await self._parse(str(entry_id), fields):
                return Delivery(
                    id=str(entry_id),
                    job=job,
                    deliveries=await self._deliveries(str(entry_id)),
                )

        return None

    async def _parse(
        self, entry_id: str, fields: dict[Any, Any]
    ) -> Optional[Job]:
        """Decode an entry; one that is not a job goes to the dead stream as
        is.
        """
        try:
            return Job.from_fields(fields)
        except (KeyError, ValueError):
            await self._move_to_dead(entry_id, fields)
            return None

    async def _deliveries(self, entry_id: str) -> int:
        pending = await self._redis.xpending_range(
            queue_settings.stream,
            queue_settings.group,
            min=entry_id,
            max=entry_id,
            count=1,
        )
        return int(pending[0]["times_delivered"]) if pending else 1
