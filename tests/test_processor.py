# Standard library imports
import asyncio
from pathlib import Path
from typing import Optional, Union

# Third-party imports
import pytest
from structlog.testing import capture_logs

# Local imports
from fetchly.cache.models import CachedItem, CachedMedia
from fetchly.extractors.enums import MediaKind, Result
from fetchly.extractors.errors import (
    ExtractionError,
    MediaTooLargeError,
    MediaTooLongError,
)
from fetchly.extractors.models import MediaItem, MediaResult
from fetchly.extractors.workspace import Workspace
from fetchly.fallback.errors import HelperError, HelperLoggedOutError
from fetchly.links.enums import Platform
from fetchly.queue.models import Job
from fetchly.telemetry.metrics import Metrics
from fetchly.worker.models import Outcome, Outgoing
from fetchly.worker.processor import JobProcessor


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

    async def put(
        self,
        url: str,
        platform: Platform,
        media_id: str,
        items: list[CachedItem],
        caption: Optional[str],
    ) -> None:
        return None


class NeverPaused:
    async def is_paused(self, platform: Platform) -> bool:
        return False


class FailingRegistry:
    def __init__(self, error: ExtractionError) -> None:
        self._error = error

    async def extract(self, platform: Platform, url: str) -> MediaResult:
        raise self._error


class FakeHelper:
    """A helper bot that has the media; keeps the jobs it was asked for."""

    def __init__(self, media: MediaResult) -> None:
        self._media = media
        self.asked: list[Job] = []

    async def fetch(self, job: Job) -> MediaResult:
        self.asked.append(job)

        return self._media


class FailingHelper:
    def __init__(self, error: HelperError) -> None:
        self._error = error

    async def fetch(self, job: Job) -> MediaResult:
        raise self._error


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(
        self, job: Job, items: list[Outgoing], caption: Optional[str] = None
    ) -> list[CachedItem]:
        self.sent += [item.media for item in items]

        return [
            CachedItem(kind=item.kind, file_id="file-id") for item in items
        ]


def _job(attempt: int) -> Job:
    return Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url="https://www.tiktok.com/@user/video/7412345678901234567",
        attempt=attempt,
    )


def _helper(tmp_path: Path) -> FakeHelper:
    workdir = tmp_path / "from-helper"
    workdir.mkdir()
    video = workdir / "001.mp4"
    video.write_bytes(b"video")

    return FakeHelper(
        MediaResult(
            platform=Platform.TIKTOK,
            media_id="helper:741",
            extractor="uasaverbot",
            items=[MediaItem(kind=MediaKind.VIDEO, path=video)],
            workdir=workdir,
            caption="",
        )
    )


def _process(
    tmp_path: Path,
    job: Job,
    error: ExtractionError,
    helper: Union[FakeHelper, FailingHelper],
    sender: FakeSender,
) -> Outcome:
    processor = JobProcessor(
        redis=FakeRedis(),
        cache=EmptyCache(),
        pauser=NeverPaused(),
        registry=FailingRegistry(error),
        helper=helper,
        workspace=Workspace(tmp_path / "work", tmp_path / "cookies"),
        sender=sender,
        metrics=Metrics(),
        max_bytes=50_000_000,
        lock_ttl_seconds=900,
        lock_wait_seconds=330,
    )

    return asyncio.run(processor.process(job))


@pytest.mark.parametrize("attempt", [1, 3])
def test_helper_is_asked_on_every_attempt_the_download_fails(
    tmp_path: Path, attempt: int
) -> None:
    helper, sender = _helper(tmp_path), FakeSender()
    job = _job(attempt)
    video = (tmp_path / "from-helper" / "001.mp4").as_uri()

    outcome = _process(
        tmp_path, job, ExtractionError("yt-dlp"), helper, sender
    )

    assert helper.asked == [job]
    assert (outcome.result, outcome.own_failure, sender.sent) == (
        Result.OK,
        Result.FAILED,
        [video],
    )


@pytest.mark.parametrize(
    "error", [MediaTooLargeError("yt-dlp"), MediaTooLongError("yt-dlp")]
)
def test_own_limits_are_never_sent_to_a_helper(
    tmp_path: Path, error: ExtractionError
) -> None:
    helper, sender = _helper(tmp_path), FakeSender()

    with pytest.raises(type(error)):
        _process(tmp_path, _job(1), error, helper, sender)

    assert (helper.asked, sender.sent) == ([], [])


@pytest.mark.parametrize(
    ("failure", "events"),
    [
        # Nobody has logged in, so the helper is just switched off
        (HelperLoggedOutError("no account is logged in"), []),
        (HelperError("busy"), [("helper_failed", "warning")]),
    ],
)
def test_only_a_helper_that_is_logged_in_is_reported_as_failed(
    tmp_path: Path, failure: HelperError, events: list[tuple[str, str]]
) -> None:
    error, sender = ExtractionError("yt-dlp"), FakeSender()

    with capture_logs() as logs, pytest.raises(ExtractionError) as raised:
        _process(tmp_path, _job(1), error, FailingHelper(failure), sender)

    assert raised.value is error
    assert [(entry["event"], entry["log_level"]) for entry in logs] == events
