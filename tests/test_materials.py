# Standard library imports
import asyncio
import json
from pathlib import Path
from typing import Optional

# Third-party imports
import pytest

# Local imports
from fetchly.config import Settings
from fetchly.extractors.enums import MediaKind
from fetchly.extractors.errors import ExtractionTimeoutError
from fetchly.extractors.models import MediaItem, MediaResult, ProcessOutput
from fetchly.links.enums import Platform
from fetchly.materials.classify import classify
from fetchly.materials.enums import MaterialKind
from fetchly.materials.registry import build_parsers

_TIKTOK = "https://www.tiktok.com/@user/photo/7412345678901234567"
_INSTAGRAM_STORY = "https://www.instagram.com/stories/someuser/1234567890"
_KINDS = {
    ".jpg": MediaKind.PHOTO,
    ".mp4": MediaKind.VIDEO,
    ".gif": MediaKind.ANIMATION,
}


def _write_output(command: list[str]) -> None:
    Path(command[-1]).write_bytes(b"video")


class FakeFfmpeg:
    """Stands in for ffprobe and ffmpeg; keeps what ffmpeg was run with."""

    def __init__(
        self,
        *,
        sound_seconds: int = 12,
        returncode: int = 0,
        writes_file: bool = True,
        error: Optional[Exception] = None,
    ) -> None:
        self._sound_seconds = sound_seconds
        self._returncode = returncode
        self._writes_file = writes_file
        self._error = error
        self.commands: list[list[str]] = []
        self.timeouts: list[float] = []

    async def run_process(
        self, command: list[str], timeout_seconds: float
    ) -> ProcessOutput:
        if command[0] == "ffprobe":
            return ProcessOutput(
                returncode=0, stdout=self._probed(command[-1]), stderr=""
            )

        self.commands.append(command)
        self.timeouts.append(timeout_seconds)
        if self._error is not None:
            raise self._error

        if self._writes_file:
            _write_output(command)

        return ProcessOutput(returncode=self._returncode, stdout="", stderr="")

    def _probed(self, path: str) -> str:
        if path.endswith(".mp3"):
            return json.dumps({"format": {"duration": self._sound_seconds}})

        return json.dumps({"streams": [{"width": 720, "height": 1280}]})


def _media(
    workdir: Path,
    names: list[str],
    *,
    platform: Platform = Platform.TIKTOK,
    sound: bool = False,
    is_story: bool = False,
) -> MediaResult:
    return MediaResult(
        platform=platform,
        media_id="post-1",
        extractor="gallery-dl",
        items=[
            MediaItem(kind=_KINDS[Path(name).suffix], path=workdir / name)
            for name in names
        ],
        workdir=workdir,
        caption="Weekend in the mountains",
        sound=workdir / "sound.mp3" if sound else None,
        is_story=is_story,
    )


def _parse(
    monkeypatch: pytest.MonkeyPatch,
    ffmpeg: FakeFfmpeg,
    material: MaterialKind,
    media: MediaResult,
    *,
    max_seconds: int = 900,
    timeout_seconds: int = 30,
) -> MediaResult:
    for module in ("slideshow", "probe"):
        monkeypatch.setattr(
            f"fetchly.extractors.{module}.run_process", ffmpeg.run_process
        )

    settings = Settings(
        _env_file=None,
        bot_token="123456:token",
        telegram_api_id=12345,
        telegram_api_hash="api-hash",
        webhook_secret="webhook-secret",
        owner_id=1001,
        postgres_password="postgres-secret",
        redis_password="redis-secret",
        max_duration_seconds=max_seconds,
        download_timeout_seconds=timeout_seconds,
    )

    return asyncio.run(build_parsers(settings)[material].parse(media))


@pytest.mark.parametrize(
    "names",
    [["01.jpg"], ["01.jpg", "02.jpg"], ["01.mp4"]],
    ids=["one photo", "several photos", "video"],
)
@pytest.mark.parametrize(
    ("url", "platform", "is_story"),
    [
        (_TIKTOK, Platform.TIKTOK, True),
        # Here only the link tells
        (_INSTAGRAM_STORY, Platform.INSTAGRAM, False),
    ],
    ids=["tiktok metadata", "instagram link"],
)
def test_story_is_a_story_whatever_files_it_has(
    tmp_path: Path,
    url: str,
    platform: Platform,
    is_story: bool,
    names: list[str],
) -> None:
    media = _media(tmp_path, names, platform=platform, is_story=is_story)

    assert classify(url, media) is MaterialKind.STORY


@pytest.mark.parametrize(
    ("url", "platform", "names", "expected"),
    [
        (_TIKTOK, Platform.TIKTOK, ["01.jpg"], MaterialKind.PHOTO),
        (_TIKTOK, Platform.TIKTOK, ["01.jpg", "02.jpg"], MaterialKind.ALBUM),
        (_TIKTOK, Platform.TIKTOK, ["01.mp4"], MaterialKind.VIDEO),
        (_TIKTOK, Platform.TIKTOK, ["01.gif"], MaterialKind.VIDEO),
        (
            "https://www.instagram.com/p/abc/",
            Platform.INSTAGRAM,
            ["01.jpg", "02.mp4"],
            MaterialKind.ALBUM,
        ),
        (
            "https://www.instagram.com/reel/abc/",
            Platform.INSTAGRAM,
            ["01.mp4"],
            MaterialKind.VIDEO,
        ),
        # The path names a story only on Instagram
        (
            "https://www.tiktok.com/stories/user/7412345678901234567",
            Platform.TIKTOK,
            ["01.jpg"],
            MaterialKind.PHOTO,
        ),
    ],
)
def test_post_that_is_not_a_story_is_told_by_its_files(
    tmp_path: Path,
    url: str,
    platform: Platform,
    names: list[str],
    expected: MaterialKind,
) -> None:
    media = _media(tmp_path, names, platform=platform)

    assert classify(url, media) is expected


@pytest.mark.parametrize(
    ("material", "names"),
    [
        (MaterialKind.STORY, ["01.jpg"]),
        (MaterialKind.STORY, ["01.jpg", "02.jpg", "03.jpg"]),
        (MaterialKind.PHOTO, ["01.jpg"]),
    ],
)
def test_photos_with_sound_become_one_video_of_every_photo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    material: MaterialKind,
    names: list[str],
) -> None:
    ffmpeg = FakeFfmpeg()
    media = _media(tmp_path, names, sound=True)

    result = _parse(monkeypatch, ffmpeg, material, media)

    first_step = ffmpeg.commands[0]
    shown = [
        Path(first_step[index + 1]).name
        for index, word in enumerate(first_step)
        if word == "-i"
    ]
    # The sound lasts 12 s, longer than any of these rounds of photos
    assert [(item.kind, item.duration) for item in result.items] == [
        (MediaKind.VIDEO, 12)
    ]
    assert shown == names


def test_video_of_the_photos_keeps_the_details_of_the_post(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    media = _media(tmp_path, ["01.jpg"], sound=True)

    result = _parse(monkeypatch, FakeFfmpeg(), MaterialKind.PHOTO, media)

    assert [item.kind for item in result.items] == [MediaKind.VIDEO]
    assert (
        result.platform,
        result.media_id,
        result.extractor,
        result.workdir,
        result.caption,
    ) == (
        Platform.TIKTOK,
        "post-1",
        "gallery-dl",
        tmp_path,
        "Weekend in the mountains",
    )


@pytest.mark.parametrize(
    ("material", "names", "sound"),
    [
        (MaterialKind.STORY, ["01.jpg", "02.jpg"], False),
        (MaterialKind.STORY, ["01.jpg", "02.mp4"], True),
        (MaterialKind.STORY, ["01.mp4"], False),
        (MaterialKind.PHOTO, ["01.jpg"], False),
        (MaterialKind.ALBUM, ["01.jpg", "02.jpg"], True),
        (MaterialKind.VIDEO, ["01.mp4"], False),
    ],
)
def test_files_that_make_no_video_are_left_untouched(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    material: MaterialKind,
    names: list[str],
    sound: bool,
) -> None:
    ffmpeg = FakeFfmpeg()
    media = _media(tmp_path, names, sound=sound)

    result = _parse(monkeypatch, ffmpeg, material, media)

    assert [item.path.name for item in result.items] == names
    assert ffmpeg.commands == []


@pytest.mark.parametrize(
    "ffmpeg",
    [
        FakeFfmpeg(returncode=1),
        FakeFfmpeg(writes_file=False),
        FakeFfmpeg(error=ExtractionTimeoutError("ffmpeg")),
        FakeFfmpeg(error=FileNotFoundError("ffmpeg")),
    ],
    ids=["fails", "writes no file", "times out", "is missing"],
)
def test_photos_stay_photos_when_ffmpeg_cannot_make_the_video(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ffmpeg: FakeFfmpeg
) -> None:
    media = _media(tmp_path, ["01.jpg", "02.jpg"], sound=True)

    result = _parse(monkeypatch, ffmpeg, MaterialKind.STORY, media)

    assert [(item.kind, item.path.name) for item in result.items] == [
        (MediaKind.PHOTO, "01.jpg"),
        (MediaKind.PHOTO, "02.jpg"),
    ]
    # Without an attempt the photos would prove nothing about the failure
    assert len(ffmpeg.commands) == 1


@pytest.mark.parametrize("material", [MaterialKind.STORY, MaterialKind.PHOTO])
@pytest.mark.parametrize(
    ("timeout_seconds", "expected"), [(45, 45), (330, 120)]
)
def test_ffmpeg_step_gets_the_download_timeout_but_at_most_two_minutes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    material: MaterialKind,
    timeout_seconds: int,
    expected: int,
) -> None:
    ffmpeg = FakeFfmpeg()
    media = _media(tmp_path, ["01.jpg"], sound=True)

    _parse(
        monkeypatch,
        ffmpeg,
        material,
        media,
        timeout_seconds=timeout_seconds,
    )

    assert set(ffmpeg.timeouts) == {expected}


@pytest.mark.parametrize("material", [MaterialKind.STORY, MaterialKind.PHOTO])
def test_video_is_cut_at_the_longest_allowed_duration(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, material: MaterialKind
) -> None:
    media = _media(tmp_path, ["01.jpg"], sound=True)

    result = _parse(
        monkeypatch,
        FakeFfmpeg(sound_seconds=1000),
        material,
        media,
        max_seconds=600,
    )

    assert [item.duration for item in result.items] == [600]
