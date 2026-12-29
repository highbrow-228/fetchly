# Standard library imports
import asyncio
from pathlib import Path
from typing import Any, Optional

# Third-party imports
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import LockNotOwnedError
from structlog.testing import capture_logs

# Local imports
from fetchly.cache.models import CachedItem
from fetchly.config import Settings
from fetchly.domain.enums import MediaKind, Platform, Result
from fetchly.extractors.errors import ExtractionError
from fetchly.extractors.models import MediaItem, MediaResult
from fetchly.extractors.workspace import Workspace
from fetchly.materials.registry import build_parsers
from fetchly.queue.models import Job
from fetchly.telemetry.metrics import Metrics
from fetchly.worker.fetcher import MediaFetcher
from fetchly.worker.models import Outcome, Outgoing
from fetchly.worker.processor import JobProcessor
from fetchly.worker.url_lock import UrlLock

_TTL_SECONDS = 0.3


class FakeLock:
    """Expires like the lock in Redis; the first renewals may fail.

    `enough` is set once it was renewed `awaited` times.
    """

    def __init__(
        self, awaited: int, failures: Optional[list[Exception]] = None
    ) -> None:
        self._awaited = awaited
        self._failures = failures or []
        self.enough = asyncio.Event()
        self._expires_at = 0.0
        self.renewals = 0
        self.released = False

    async def acquire(self) -> bool:
        self._expires_at = asyncio.get_running_loop().time() + _TTL_SECONDS

        return True

    async def reacquire(self) -> bool:
        self.renewals += 1
        if self.renewals == self._awaited:
            self.enough.set()

        if self._failures:
            raise self._failures.pop(0)

        now = asyncio.get_running_loop().time()
        if self.released or now >= self._expires_at:
            raise LockNotOwnedError("expired")

        self._expires_at = now + _TTL_SECONDS

        return True

    async def release(self) -> None:
        self.released = True


class FakeRedis:
    def __init__(self, lock: FakeLock) -> None:
        self._lock = lock

    def lock(self, name: str, **_: Any) -> FakeLock:
        return self._lock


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


class FakeSender:
    async def send(
        self, job: Job, items: list[Outgoing], caption: Optional[str] = None
    ) -> list[CachedItem]:
        return [CachedItem(kind=item.kind, file_id="id") for item in items]


class SlowRegistry:
    """A download that lasts until the lock was renewed enough times."""

    def __init__(
        self,
        lock: FakeLock,
        media: MediaResult,
        *,
        error: Optional[ExtractionError] = None,
        extra_seconds: float = 0,
    ) -> None:
        self._lock = lock
        self._media = media
        self._error = error
        self._extra = extra_seconds

    async def extract(self, platform: Platform, url: str) -> MediaResult:
        async with asyncio.timeout(3):
            await self._lock.enough.wait()

        await asyncio.sleep(self._extra)
        if self._error:
            raise self._error

        return self._media


def _photo(tmp_path: Path) -> MediaResult:
    workdir = tmp_path / "downloaded"
    workdir.mkdir()
    photo = workdir / "01.jpg"
    photo.write_bytes(b"photo")

    return MediaResult(
        platform=Platform.TIKTOK,
        media_id="741",
        extractor="gallery-dl",
        items=[MediaItem(kind=MediaKind.PHOTO, path=photo)],
        workdir=workdir,
    )


async def _process(
    tmp_path: Path, lock: FakeLock, registry: SlowRegistry
) -> Outcome:
    settings = Settings(
        _env_file=None,
        bot_token="123456:token",
        telegram_api_id=12345,
        telegram_api_hash="api-hash",
        webhook_secret="webhook-secret",
        owner_id=1001,
        postgres_password="postgres-secret",
        redis_password="redis-secret",
    )
    processor = JobProcessor(
        cache=EmptyCache(),
        url_lock=UrlLock(
            FakeRedis(lock),
            ttl_seconds=_TTL_SECONDS,
            wait_seconds=1,
        ),
        fetcher=MediaFetcher(
            pauser=NeverPaused(),
            registry=registry,
            helper=None,
            metrics=Metrics(),
        ),
        parsers=build_parsers(settings),
        workspace=Workspace(tmp_path / "work", tmp_path / "cookies"),
        sender=FakeSender(),
        metrics=Metrics(),
        max_bytes=50_000_000,
    )

    return await processor.process(
        Job(
            chat_id=-1001,
            chat_type="supergroup",
            message_id=7,
            platform=Platform.TIKTOK,
            url="https://www.tiktok.com/@user/video/7412345678901234567",
        )
    )


def _lock_events(logs: list[Any]) -> list[Any]:
    return [entry for entry in logs if entry["event"].startswith("url_lock")]


@pytest.mark.parametrize(
    ("error", "result"),
    [(None, Result.OK), (ExtractionError("yt-dlp"), Result.FAILED)],
    ids=["sent", "failed"],
)
def test_lock_outlives_its_ttl_and_is_let_go_when_the_job_ends(
    tmp_path: Path, error: Optional[ExtractionError], result: Result
) -> None:
    lock = FakeLock(4)
    registry = SlowRegistry(lock, _photo(tmp_path), error=error)

    async def scenario() -> tuple[Result, int, int]:
        try:
            ended = (await _process(tmp_path, lock, registry)).result
        except ExtractionError as raised:
            ended = raised.result

        at_the_end = lock.renewals
        # Two more renewals would fit in
        await asyncio.sleep(0.25)

        return ended, at_the_end, lock.renewals

    with capture_logs() as logs:
        ended, at_the_end, later = asyncio.run(scenario())

    assert ended == result
    assert later == at_the_end
    assert lock.released is True
    assert _lock_events(logs) == []


def test_lost_lock_is_logged_once_and_the_job_goes_on(tmp_path: Path) -> None:
    lock = FakeLock(1, [LockNotOwnedError("not owned")])
    # Two more renewals would fit in after the lost one
    registry = SlowRegistry(lock, _photo(tmp_path), extra_seconds=0.25)

    with capture_logs() as logs:
        outcome = asyncio.run(_process(tmp_path, lock, registry))

    assert (outcome.result, lock.renewals) == (Result.OK, 1)
    assert _lock_events(logs) == [
        {
            "event": "url_lock_lost",
            "log_level": "warning",
            "platform": "tiktok",
        }
    ]


def test_failed_renewal_is_logged_and_tried_again(tmp_path: Path) -> None:
    lock = FakeLock(2, [RedisConnectionError("Connection refused")])
    # The download ends only after a second renewal
    registry = SlowRegistry(lock, _photo(tmp_path))

    with capture_logs() as logs:
        outcome = asyncio.run(_process(tmp_path, lock, registry))

    assert outcome.result == Result.OK
    assert _lock_events(logs) == [
        {
            "event": "url_lock_renewal_failed",
            "log_level": "warning",
            "platform": "tiktok",
            "error": "ConnectionError",
        }
    ]
