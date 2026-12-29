# Standard library imports
import asyncio
import json
import re
import time
from types import TracebackType
from typing import Any, Optional

# Third-party imports
import pytest
from pydantic import ValidationError

# Local imports
from fetchly.domain.enums import Platform
from fetchly.queue.config import QueueSettings
from fetchly.queue.models import Delivery, Job
from fetchly.queue.streams import JobQueue

_URL = "https://www.tiktok.com/@user/video/7412345678901234567"


class FakePipeline:
    def __init__(self, redis: "FakeRedis", transaction: bool) -> None:
        self._redis = redis
        self._transaction = transaction
        self._queued: list[tuple[Any, ...]] = []

    async def __aenter__(self) -> "FakePipeline":
        return self

    async def __aexit__(
        self,
        error_type: Optional[type[BaseException]],
        error: Optional[BaseException],
        traceback: Optional[TracebackType],
    ) -> None:
        return None

    def xadd(
        self,
        stream: str,
        fields: dict[str, str],
        maxlen: Optional[int] = None,
        approximate: bool = True,
    ) -> None:
        # Without maxlen Redis trims nothing
        trim = () if maxlen is None else (maxlen, approximate)
        self._queued.append(("xadd", stream, fields, *trim))

    def zadd(self, key: str, mapping: dict[str, float]) -> None:
        self._queued.append(("zadd", key, mapping))

    def xack(self, stream: str, group: str, entry_id: str) -> None:
        self._queued.append(("xack", stream, group, entry_id))

    def xdel(self, stream: str, entry_id: str) -> None:
        self._queued.append(("xdel", stream, entry_id))

    async def execute(self) -> None:
        # Nothing reaches Redis before the pipeline is executed
        self._redis.commands.extend(self._queued)
        if self._transaction:
            self._redis.transactions.append(self._queued)


class FakeRedis:
    def __init__(self) -> None:
        self.commands: list[tuple[Any, ...]] = []
        self.transactions: list[list[tuple[Any, ...]]] = []

    def register_script(self, script: str) -> None:
        return None

    def pipeline(self, transaction: bool) -> FakePipeline:
        return FakePipeline(self, transaction)


def test_retry_schedules_the_next_attempt_and_frees_the_stream_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = FakeRedis()
    queue = JobQueue(
        redis,
        "worker-1",
        claim_idle_ms=60_000,
        block_ms=5_000,
    )
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url=_URL,
        id="job-1",
        queued_at=990.5,
        attempt=2,
    )
    monkeypatch.setattr("fetchly.queue.streams.time.time", lambda: 1000.0)

    asyncio.run(queue.retry(Delivery(id="5-0", job=job, deliveries=1), 60))

    scheduled = [
        (key, member.split("|", 1)[0], json.loads(member.split("|", 1)[1]))
        for command, key, mapping in (
            command for command in redis.commands if command[0] == "zadd"
        )
        for member in mapping
    ]
    due = [
        score
        for command in redis.commands
        if command[0] == "zadd"
        for score in command[2].values()
    ]
    assert scheduled == [
        (
            "fetchly:jobs:delayed",
            "5-0",
            {
                "chat_id": "-1001",
                "chat_type": "supergroup",
                "message_id": "7",
                "platform": "tiktok",
                "url": _URL,
                "attempt": "3",
                "id": "job-1",
                "queued_at": "990.5",
            },
        )
    ]
    # 60 s after the faked clock
    assert due == [pytest.approx(1060.0)]
    assert [command for command in redis.commands if command[0] != "zadd"] == [
        ("xack", "fetchly:jobs", "workers", "5-0"),
        ("xdel", "fetchly:jobs", "5-0"),
    ]


def test_retry_after_a_worker_died_does_not_repeat_the_attempt_number() -> (
    None
):
    redis = FakeRedis()
    queue = JobQueue(redis, "worker-1", claim_idle_ms=60_000, block_ms=5_000)
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url=_URL,
    )

    # The first worker died, so this delivery is attempt 2
    asyncio.run(queue.retry(Delivery(id="5-0", job=job, deliveries=2), 60))

    members = [
        member
        for command in redis.commands
        if command[0] == "zadd"
        for member in command[2]
    ]
    assert [
        json.loads(member.split("|", 1)[1])["attempt"] for member in members
    ] == ["3"]


def test_job_read_from_the_queue_is_the_one_that_was_put_there() -> None:
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url=_URL,
        id="job-1",
        queued_at=1767323045.123456,
        attempt=2,
    )

    assert Job.from_fields(job.to_fields()) == job


def test_entry_of_the_previous_version_gets_an_id_it_keeps() -> None:
    entry = {
        "chat_id": "-1001",
        "chat_type": "supergroup",
        "message_id": "7",
        "platform": "tiktok",
        "url": _URL,
        "attempt": "2",
    }

    first, second = Job.from_fields(entry), Job.from_fields(entry)

    assert first.id != second.id
    assert re.fullmatch(r"[0-9a-f]{32}", first.id)
    assert first.queued_at is None
    # The unknown time stays out of the entry
    assert first.to_fields() == {**entry, "id": first.id}


def test_new_job_knows_when_it_was_queued() -> None:
    before = time.time()
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url=_URL,
    )

    assert before <= float(job.to_fields()["queued_at"]) <= time.time()


def test_jobs_of_a_message_are_added_in_order_in_one_transaction() -> None:
    redis = FakeRedis()
    queue = JobQueue(redis, "gateway", claim_idle_ms=60_000, block_ms=5_000)
    jobs = [
        Job(
            chat_id=-1001,
            chat_type="supergroup",
            message_id=7,
            platform=Platform.TIKTOK,
            url=_URL,
            id=job_id,
            queued_at=990.5,
        )
        for job_id in ("job-1", "job-2")
    ]
    fields = {
        "chat_id": "-1001",
        "chat_type": "supergroup",
        "message_id": "7",
        "platform": "tiktok",
        "url": _URL,
        "attempt": "1",
        "queued_at": "990.5",
    }

    asyncio.run(queue.enqueue_many(jobs))

    assert redis.transactions == [
        [
            ("xadd", "fetchly:jobs", {**fields, "id": "job-1"}),
            ("xadd", "fetchly:jobs", {**fields, "id": "job-2"}),
        ]
    ]


class RedisWithOneEntry(FakeRedis):
    """Has one new entry in the stream and nothing abandoned."""

    def __init__(self, entry_id: str, fields: dict[str, str]) -> None:
        super().__init__()
        self._entry = (entry_id, fields)

    def register_script(self, script: str) -> Any:
        async def promote(keys: list[str], args: list[float]) -> int:
            return 0

        return promote

    async def xautoclaim(self, *_: Any, **__: Any) -> list[Any]:
        return ["0-0", [], []]

    async def xreadgroup(self, *_: Any, **__: Any) -> list[Any]:
        return [["fetchly:jobs", [self._entry]]]


def test_buried_job_goes_to_the_dead_stream_of_limited_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "fetchly.queue.streams.queue_settings",
        QueueSettings(dead_max_length=50),
    )
    redis = FakeRedis()
    queue = JobQueue(redis, "worker-1", claim_idle_ms=60_000, block_ms=5_000)
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url=_URL,
        id="job-1",
        queued_at=990.5,
    )

    asyncio.run(queue.bury(Delivery(id="5-0", job=job, deliveries=1)))

    fields = {
        "chat_id": "-1001",
        "chat_type": "supergroup",
        "message_id": "7",
        "platform": "tiktok",
        "url": _URL,
        "attempt": "1",
        "id": "job-1",
        "queued_at": "990.5",
    }
    # True: trimmed about to the limit, MAXLEN ~
    assert redis.transactions == [
        [
            ("xadd", "fetchly:jobs:dead", fields, 50, True),
            ("xack", "fetchly:jobs", "workers", "5-0"),
            ("xdel", "fetchly:jobs", "5-0"),
        ]
    ]


def test_entry_that_is_not_a_job_goes_to_the_dead_stream_of_limited_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "fetchly.queue.streams.queue_settings",
        QueueSettings(dead_max_length=50),
    )
    redis = RedisWithOneEntry("5-0", {"url": _URL})
    queue = JobQueue(redis, "worker-1", claim_idle_ms=60_000, block_ms=5_000)

    assert asyncio.run(queue.next()) is None

    assert redis.transactions == [
        [
            ("xadd", "fetchly:jobs:dead", {"url": _URL}, 50, True),
            ("xack", "fetchly:jobs", "workers", "5-0"),
            ("xdel", "fetchly:jobs", "5-0"),
        ]
    ]


def test_dead_stream_of_zero_length_is_refused() -> None:
    with pytest.raises(ValidationError, match="dead_max_length"):
        QueueSettings(dead_max_length=0)
