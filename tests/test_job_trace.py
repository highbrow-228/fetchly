# Standard library imports
import asyncio
import contextlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Optional, Union

# Third-party imports
import pytest
import structlog
from redis.exceptions import ConnectionError as RedisConnectionError

# Local imports
from fetchly.cache.models import CachedItem, CachedMedia
from fetchly.config import Settings
from fetchly.domain.enums import MediaKind, Platform
from fetchly.extractors.errors import ExtractionError, ExtractionFailedError
from fetchly.extractors.models import MediaItem, MediaResult
from fetchly.extractors.registry import ExtractorRegistry
from fetchly.extractors.workspace import Workspace
from fetchly.materials.registry import build_parsers
from fetchly.queue.models import Delivery, Job
from fetchly.telemetry.metrics import Metrics
from fetchly.telemetry.trace import collect_trace
from fetchly.worker.consumer import Consumer
from fetchly.worker.fetcher import MediaFetcher
from fetchly.worker.models import Outgoing
from fetchly.worker.processor import JobProcessor
from fetchly.worker.reporter import Reporter
from fetchly.worker.url_lock import UrlLock

_STORY = "https://www.instagram.com/stories/some_user/3141592653589793238"


class FakeQueue:
    """Hands a retried job out again at once; stops the consumer when empty."""

    def __init__(
        self,
        delivery: Delivery,
        stop: asyncio.Event,
        retry_error: Optional[Exception],
    ) -> None:
        self._waiting = [delivery]
        self._stop = stop
        self._retry_error = retry_error

    async def next(self) -> Optional[Delivery]:
        if not self._waiting:
            self._stop.set()
            return None

        return self._waiting.pop()

    async def retry(self, delivery: Delivery, delay_seconds: float) -> None:
        if self._retry_error is not None:
            raise self._retry_error

        self._waiting.append(
            Delivery(
                id="6-0",
                job=delivery.job.model_copy(
                    update={"attempt": delivery.attempt + 1}
                ),
                deliveries=1,
            )
        )

    async def bury(self, delivery: Delivery) -> None:
        return None

    async def ack(self, delivery: Delivery) -> None:
        return None


class FakeTool:
    """An extractor that gives the next of its answers on every call."""

    def __init__(
        self, name: str, answers: list[Union[MediaResult, ExtractionError]]
    ) -> None:
        self.name = name
        self._answers = list(answers)

    def supports(self, url: str) -> bool:
        return True

    async def extract(self, url: str) -> MediaResult:
        answer = self._answers.pop(0)
        if isinstance(answer, ExtractionError):
            raise answer

        return answer


class FakeEvents:
    """Keeps every recorded attempt."""

    def __init__(self) -> None:
        self.attempts: list[dict[str, Any]] = []

    async def record(self, *, events: list[Any], **attempt: Any) -> None:
        self.attempts.append({**attempt, "events": list(events)})


class FakeLock:
    async def acquire(self) -> bool:
        return True

    async def release(self) -> None:
        return None


class FakeRedis:
    def lock(self, name: str, timeout: int, blocking_timeout: int) -> FakeLock:
        return FakeLock()


class EmptyCache:
    async def get(self, url: str) -> Optional[CachedMedia]:
        return None

    async def put(self, *_: Any) -> None:
        return None


class NeverPaused:
    async def is_paused(self, platform: Platform) -> bool:
        return False

    async def succeeded(self, platform: Platform) -> None:
        return None


class FakeSender:
    async def send(
        self, job: Job, items: list[Outgoing], caption: Optional[str] = None
    ) -> list[CachedItem]:
        return [
            CachedItem(kind=item.kind, file_id="file-id") for item in items
        ]


class FakeBot:
    async def set_message_reaction(self, *_: Any, **options: Any) -> None:
        return None

    async def send_message(self, *_: Any, **options: Any) -> None:
        return None


class FakeTracker:
    async def finish(
        self, chat_id: int, message_id: int, *, failed: bool
    ) -> Optional[bool]:
        return failed


class FakeChats:
    async def ensure(self, chat_id: int, chat_type: str) -> None:
        return None


class FakeDownloads:
    async def record(self, **row: Any) -> None:
        return None


class FakeLoginAlert:
    async def refused(self, platform: Platform) -> None:
        return None

    async def succeeded(self, platform: Platform) -> None:
        return None


@contextlib.contextmanager
def _traced_logs() -> Iterator[None]:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            collect_trace,
        ],
        logger_factory=structlog.testing.ReturnLoggerFactory(),
        cache_logger_on_first_use=False,
    )
    try:
        yield
    finally:
        structlog.reset_defaults()


def _story(tmp_path: Path) -> MediaResult:
    """A video story of 5 bytes."""
    workdir = tmp_path / "downloaded"
    workdir.mkdir()
    video = workdir / "001.mp4"
    video.write_bytes(b"video")

    return MediaResult(
        platform=Platform.INSTAGRAM,
        media_id="314",
        extractor="gallery-dl",
        items=[MediaItem(kind=MediaKind.VIDEO, path=video, duration=12)],
        workdir=workdir,
        is_story=True,
    )


def _consume(
    tmp_path: Path,
    tools: list[FakeTool],
    *,
    queued_at: Optional[float] = None,
    deliveries: int = 1,
    max_attempts: int = 4,
    retry_error: Optional[Exception] = None,
) -> list[dict[str, Any]]:
    """The attempts recorded while the real worker handled a story; only the
    outside world is fake.
    """
    settings = Settings(
        _env_file=None,
        bot_token="123456:token",
        telegram_api_id=12345,
        telegram_api_hash="api-hash",
        webhook_secret="webhook-secret",
        owner_id=1001,
        postgres_password="postgres-secret",
        redis_password="redis-secret",
        max_duration_seconds=900,
        download_timeout_seconds=300,
    )
    job = Job(
        id="job-1",
        queued_at=queued_at,
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.INSTAGRAM,
        url=_STORY,
    )
    metrics, events = Metrics(), FakeEvents()
    processor = JobProcessor(
        cache=EmptyCache(),
        url_lock=UrlLock(
            FakeRedis(),
            ttl_seconds=900,
            wait_seconds=330,
        ),
        fetcher=MediaFetcher(
            pauser=NeverPaused(),
            registry=ExtractorRegistry({Platform.INSTAGRAM: tools}),
            helper=None,
            metrics=metrics,
        ),
        parsers=build_parsers(settings),
        workspace=Workspace(tmp_path / "work", tmp_path / "cookies"),
        sender=FakeSender(),
        metrics=metrics,
        max_bytes=50_000_000,
    )
    reporter = Reporter(
        bot=FakeBot(),
        tracker=FakeTracker(),
        chats=FakeChats(),
        downloads=FakeDownloads(),
        metrics=metrics,
        login_alert=FakeLoginAlert(),
    )

    async def consume() -> None:
        stop = asyncio.Event()
        delivery = Delivery(id="5-0", job=job, deliveries=deliveries)
        consumer = Consumer(
            FakeQueue(delivery, stop, retry_error),
            processor,
            reporter,
            events,
            max_attempts=max_attempts,
            heartbeat_seconds=3600,
            idle_seconds=0,
        )
        async with asyncio.timeout(5):
            await consumer.run(stop)

    with _traced_logs():
        asyncio.run(consume())

    return events.attempts


def _names(attempt: dict[str, Any]) -> list[str]:
    return [event.event for event in attempt["events"]]


def _fields(attempt: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [event.fields for event in attempt["events"] if event.event == name]


def test_way_of_a_story_from_the_queue_to_the_chat_is_recorded(
    tmp_path: Path,
) -> None:
    ytdlp = FakeTool(
        "yt-dlp",
        [ExtractionFailedError("yt-dlp", 1, "error: unsupported page")],
    )
    gallerydl = FakeTool("gallery-dl", [_story(tmp_path)])

    attempts = _consume(tmp_path, [ytdlp, gallerydl])

    assert len(attempts) == 1
    events = attempts[0].pop("events")
    assert attempts[0] == {
        "job_id": "job-1",
        "attempt": 1,
        "chat_id": -1001,
        "message_id": 7,
        "platform": "instagram",
        "url": _STORY,
    }
    steps = [(event.level, event.event, event.fields) for event in events]
    # Measured, so it differs from run to run
    steps[-1][2].pop("duration_ms")
    # Exact fields, so the link is in none of them
    assert steps == [
        (
            "info",
            "job_started",
            {
                "chat_id": -1001,
                "platform": "instagram",
                "deliveries": 1,
                "queued_seconds": None,
            },
        ),
        (
            "warning",
            "extractor_failed",
            {
                "platform": "instagram",
                "tool": "yt-dlp",
                "result": "failed",
                "exit_code": 1,
                "error": "error: unsupported page",
            },
        ),
        (
            "info",
            "extractor_succeeded",
            {
                "platform": "instagram",
                "tool": "gallery-dl",
                "media_id": "314",
                "items": [{"kind": "video", "bytes": 5, "seconds": 12}],
                "has_sound": False,
                "is_story": True,
            },
        ),
        (
            "info",
            "material_parsed",
            {
                "platform": "instagram",
                "material": "story",
                "items": ["video"],
            },
        ),
        (
            "info",
            "media_sent",
            {"platform": "instagram", "items": ["video"], "bytes": 5},
        ),
        (
            "info",
            "job_finished",
            {
                "chat_id": -1001,
                "platform": "instagram",
                "result": "ok",
                "from_cache": False,
                "own_failure": None,
                "helper_refused": False,
                "detail": None,
                "size_bytes": 5,
            },
        ),
    ]


def test_retried_job_is_recorded_under_the_same_id_with_the_next_attempt(
    tmp_path: Path,
) -> None:
    tool = FakeTool("yt-dlp", [ExtractionError("yt-dlp"), _story(tmp_path)])

    attempts = _consume(tmp_path, [tool])

    assert [
        (attempt["job_id"], attempt["attempt"], attempt["url"])
        for attempt in attempts
    ] == [("job-1", 1, _STORY), ("job-1", 2, _STORY)]
    assert [_names(attempt) for attempt in attempts] == [
        [
            "job_started",
            "extractor_failed",
            "extraction_failed",
            "retry_scheduled",
        ],
        [
            "job_started",
            "extractor_succeeded",
            "material_parsed",
            "media_sent",
            "job_finished",
        ],
    ]
    # The first retry waits 10 s
    assert _fields(attempts[0], "retry_scheduled") == [
        {"result": "failed", "delay_seconds": 10}
    ]


def test_events_are_recorded_when_the_retry_cannot_be_queued(
    tmp_path: Path,
) -> None:
    tool = FakeTool("yt-dlp", [ExtractionError("yt-dlp")])

    attempts = _consume(
        tmp_path, [tool], retry_error=RedisConnectionError("down")
    )

    assert [_names(attempt) for attempt in attempts] == [
        [
            "job_started",
            "extractor_failed",
            "extraction_failed",
            "retry_scheduled",
        ]
    ]


def test_job_out_of_attempts_is_recorded_as_buried(tmp_path: Path) -> None:
    tool = FakeTool("yt-dlp", [ExtractionError("yt-dlp")])

    attempts = _consume(tmp_path, [tool], max_attempts=1)

    assert [_names(attempt) for attempt in attempts] == [
        [
            "job_started",
            "extractor_failed",
            "extraction_failed",
            "job_buried",
            "job_finished",
        ]
    ]
    assert _fields(attempts[0], "job_buried") == [
        {"reason": "attempts_used_up"}
    ]


def test_job_that_keeps_killing_workers_is_recorded_as_buried(
    tmp_path: Path,
) -> None:
    attempts = _consume(tmp_path, [], deliveries=5, max_attempts=4)

    assert [attempt["attempt"] for attempt in attempts] == [5]
    assert _names(attempts[0]) == ["job_started", "job_buried", "job_finished"]
    assert _fields(attempts[0], "job_started")[0]["deliveries"] == 5
    assert _fields(attempts[0], "job_buried") == [
        {"reason": "workers_keep_dying"}
    ]


def test_start_of_a_job_says_how_long_it_was_queued(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("fetchly.worker.consumer.time.time", lambda: 1012.5)
    tool = FakeTool("yt-dlp", [_story(tmp_path)])

    attempts = _consume(tmp_path, [tool], queued_at=1000.0)

    started = _fields(attempts[0], "job_started")
    assert [fields["queued_seconds"] for fields in started] == [
        pytest.approx(12.5)
    ]
