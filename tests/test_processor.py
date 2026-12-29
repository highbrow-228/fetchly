# Standard library imports
import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Optional, Union

# Third-party imports
import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendVideo
from structlog.testing import capture_logs

# Local imports
from fetchly.cache.models import CachedItem, CachedMedia
from fetchly.config import Settings
from fetchly.domain.enums import MediaKind, Platform, Result
from fetchly.extractors.errors import (
    ExtractionError,
    MediaTooLargeError,
    MediaTooLongError,
)
from fetchly.extractors.models import MediaItem, MediaResult, ProcessOutput
from fetchly.extractors.workspace import Workspace
from fetchly.fallback.errors import HelperError, HelperLoggedOutError
from fetchly.materials.registry import build_parsers
from fetchly.queue.models import Job
from fetchly.telemetry.metrics import Metrics
from fetchly.worker.fetcher import MediaFetcher
from fetchly.worker.models import Outcome, Outgoing
from fetchly.worker.processor import JobProcessor
from fetchly.worker.url_lock import UrlLock

type RunProcess = Callable[[list[str], float], Awaitable[ProcessOutput]]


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


class FilledCache(EmptyCache):
    """Has a video for every link until it is told to forget it."""

    def __init__(self) -> None:
        self._media: Optional[CachedMedia] = CachedMedia(
            items=[CachedItem(kind=MediaKind.VIDEO, file_id="cached-id")],
            caption="",
        )

    async def get(self, url: str) -> Optional[CachedMedia]:
        return self._media

    async def forget(self, url: str) -> None:
        self._media = None


class NeverPaused:
    async def is_paused(self, platform: Platform) -> bool:
        return False

    async def succeeded(self, platform: Platform) -> None:
        return None


class FailingRegistry:
    def __init__(self, error: ExtractionError) -> None:
        self._error = error

    async def extract(self, platform: Platform, url: str) -> MediaResult:
        raise self._error


class FakeRegistry:
    def __init__(self, media: MediaResult) -> None:
        self._media = media

    async def extract(self, platform: Platform, url: str) -> MediaResult:
        return self._media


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
        self.kinds: list[MediaKind] = []

    async def send(
        self, job: Job, items: list[Outgoing], caption: Optional[str] = None
    ) -> list[CachedItem]:
        self.sent += [item.media for item in items]
        self.kinds += [item.kind for item in items]

        return [
            CachedItem(kind=item.kind, file_id="file-id") for item in items
        ]


class StaleFileIdSender(FakeSender):
    """Telegram no longer knows the cached file."""

    async def send(
        self, job: Job, items: list[Outgoing], caption: Optional[str] = None
    ) -> list[CachedItem]:
        if [item.media for item in items] == ["cached-id"]:
            raise TelegramBadRequest(
                SendVideo(chat_id=job.chat_id, video="cached-id"),
                "Bad Request: wrong file identifier/HTTP URL specified",
            )

        return await super().send(job, items, caption)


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


def _downloaded(
    tmp_path: Path, photos: list[str], *, is_story: bool
) -> MediaResult:
    """Photos of a TikTok post with a sound, 1 byte each."""
    workdir = tmp_path / "downloaded"
    workdir.mkdir()
    for name in photos:
        (workdir / name).write_bytes(b"p")

    return MediaResult(
        platform=Platform.TIKTOK,
        media_id="741",
        extractor="gallery-dl",
        items=[
            MediaItem(kind=MediaKind.PHOTO, path=workdir / name)
            for name in photos
        ],
        workdir=workdir,
        sound=workdir / "sound.mp3",
        is_story=is_story,
    )


def _write_output(command: list[str]) -> None:
    Path(command[-1]).write_bytes(b"video")


async def _make_video(
    command: list[str], timeout_seconds: float
) -> ProcessOutput:
    """Stands in for ffprobe and ffmpeg; the made video has 5 bytes."""
    if command[0] == "ffmpeg":
        _write_output(command)

    probed = {
        "streams": [{"width": 720, "height": 1280}],
        "format": {"duration": "12.0"},
    }

    return ProcessOutput(returncode=0, stdout=json.dumps(probed), stderr="")


async def _crash(command: list[str], timeout_seconds: float) -> ProcessOutput:
    raise RuntimeError("unexpected")


def _use_tools(
    monkeypatch: pytest.MonkeyPatch, run_process: RunProcess
) -> None:
    for module in ("slideshow", "probe"):
        monkeypatch.setattr(
            f"fetchly.extractors.{module}.run_process", run_process
        )


def _process(
    tmp_path: Path,
    job: Job,
    registry: Union[FakeRegistry, FailingRegistry],
    helper: Union[FakeHelper, FailingHelper, None],
    sender: FakeSender,
    *,
    max_bytes: int = 50_000_000,
    cache: Optional[EmptyCache] = None,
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
        max_duration_seconds=900,
        download_timeout_seconds=300,
    )
    processor = JobProcessor(
        cache=cache or EmptyCache(),
        url_lock=UrlLock(
            FakeRedis(),
            ttl_seconds=900,
            wait_seconds=330,
        ),
        fetcher=MediaFetcher(
            pauser=NeverPaused(),
            registry=registry,
            helper=helper,
            metrics=Metrics(),
        ),
        parsers=build_parsers(settings),
        workspace=Workspace(tmp_path / "work", tmp_path / "cookies"),
        sender=sender,
        metrics=Metrics(),
        max_bytes=max_bytes,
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
        tmp_path,
        job,
        FailingRegistry(ExtractionError("yt-dlp")),
        helper,
        sender,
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
        _process(tmp_path, _job(1), FailingRegistry(error), helper, sender)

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
        _process(
            tmp_path,
            _job(1),
            FailingRegistry(error),
            FailingHelper(failure),
            sender,
        )

    assert raised.value is error
    assert [(entry["event"], entry["log_level"]) for entry in logs] == events


@pytest.mark.parametrize(
    ("photos", "is_story", "expected"),
    [
        (["01.jpg", "02.jpg"], False, [MediaKind.PHOTO, MediaKind.PHOTO]),
        (["01.jpg", "02.jpg"], True, [MediaKind.VIDEO]),
        (["01.jpg"], False, [MediaKind.VIDEO]),
    ],
    ids=["photos of a post", "photos of a story", "one photo of a post"],
)
def test_photos_with_sound_are_sent_as_a_video_for_a_story_or_one_photo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    photos: list[str],
    is_story: bool,
    expected: list[MediaKind],
) -> None:
    _use_tools(monkeypatch, _make_video)
    media = _downloaded(tmp_path, photos, is_story=is_story)
    sender = FakeSender()

    outcome = _process(tmp_path, _job(1), FakeRegistry(media), None, sender)

    assert (outcome.result, sender.kinds) == (Result.OK, expected)


def test_video_made_of_small_photos_is_held_to_the_size_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_tools(monkeypatch, _make_video)
    media = _downloaded(tmp_path, ["01.jpg"], is_story=False)
    sender = FakeSender()

    # The photo has 1 byte, the video 5
    with pytest.raises(MediaTooLargeError):
        _process(
            tmp_path,
            _job(1),
            FakeRegistry(media),
            None,
            sender,
            max_bytes=4,
        )

    assert sender.sent == []


def test_downloaded_files_are_deleted_when_the_parser_crashes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _use_tools(monkeypatch, _crash)
    media = _downloaded(tmp_path, ["01.jpg"], is_story=False)

    with pytest.raises(RuntimeError, match="unexpected"):
        _process(tmp_path, _job(1), FakeRegistry(media), None, FakeSender())

    assert not media.workdir.exists()


def test_media_sent_from_the_cache_is_logged_as_such(tmp_path: Path) -> None:
    sender = FakeSender()

    with capture_logs() as logs:
        outcome = _process(
            tmp_path,
            _job(1),
            FailingRegistry(ExtractionError("yt-dlp")),
            None,
            sender,
            cache=FilledCache(),
        )

    assert (outcome.from_cache, sender.sent) == (True, ["cached-id"])
    assert logs == [
        {
            "event": "cache_hit",
            "log_level": "info",
            "platform": "tiktok",
            "items": ["video"],
        }
    ]


def test_stale_cached_file_is_logged_before_the_new_download(
    tmp_path: Path,
) -> None:
    media = _downloaded(tmp_path, ["01.jpg", "02.jpg"], is_story=False)
    sender = StaleFileIdSender()

    with capture_logs() as logs:
        outcome = _process(
            tmp_path,
            _job(1),
            FakeRegistry(media),
            None,
            sender,
            cache=FilledCache(),
        )

    assert (outcome.from_cache, sender.kinds) == (
        False,
        [MediaKind.PHOTO, MediaKind.PHOTO],
    )
    assert [entry["event"] for entry in logs] == [
        "cache_stale",
        "material_parsed",
        "media_sent",
    ]
