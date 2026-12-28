# Standard library imports
import asyncio
from pathlib import Path
from typing import Any, Optional

# Third-party imports
import pytest

# Local imports
from fetchly.extractors.models import MediaItem, ProcessOutput, VideoInfo
from fetchly.extractors.slideshow import build_slideshow


class FakeFfmpeg:
    """Writes the output file of every ffmpeg command and keeps the commands"""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    async def run_process(
        self, command: list[str], timeout_seconds: float
    ) -> ProcessOutput:
        self.commands.append(command)
        self._write_output(command)

        return ProcessOutput(returncode=0, stdout="", stderr="")

    def _write_output(self, command: list[str]) -> None:
        Path(command[-1]).write_bytes(b"video")


def _build(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ffmpeg: FakeFfmpeg,
    *,
    photos: int,
    photo_size: tuple[int, int] = (720, 1280),
    audio_seconds: Optional[int],
    max_seconds: int = 900,
) -> Optional[MediaItem]:
    audio = tmp_path / "sound.mp3"

    async def probe_video(path: Path, timeout_seconds: float) -> VideoInfo:
        if path == audio:
            return VideoInfo(width=None, height=None, duration=audio_seconds)

        return VideoInfo(
            width=photo_size[0], height=photo_size[1], duration=None
        )

    monkeypatch.setattr(
        "fetchly.extractors.slideshow.run_process", ffmpeg.run_process
    )
    monkeypatch.setattr(
        "fetchly.extractors.slideshow.probe_video", probe_video
    )

    return asyncio.run(
        build_slideshow(
            [tmp_path / f"{number:02}.jpg" for number in range(photos)],
            audio,
            max_seconds=max_seconds,
            timeout_seconds=30,
        )
    )


# Every photo is shown for 3 s
@pytest.mark.parametrize(
    ("post", "expected"),
    [
        # The sound is longer than one 6 s round
        ({"photos": 2, "audio_seconds": 20}, 20),
        # The sound is shorter than one 15 s round
        ({"photos": 5, "audio_seconds": 4}, 15),
        ({"photos": 2, "audio_seconds": None}, 6),
        ({"photos": 2, "audio_seconds": 1000, "max_seconds": 900}, 900),
        # Even one round does not fit into the limit
        ({"photos": 5, "audio_seconds": 4, "max_seconds": 10}, 10),
    ],
)
def test_video_lasts_as_long_as_the_sound_within_one_round_and_the_limit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    post: dict[str, Any],
    expected: int,
) -> None:
    ffmpeg = FakeFfmpeg()

    video = _build(monkeypatch, tmp_path, ffmpeg, **post)

    final = ffmpeg.commands[-1]
    assert video is not None
    assert (video.duration, final[final.index("-t") + 1]) == (
        expected,
        str(expected),
    )


@pytest.mark.parametrize(
    ("photo_size", "expected"),
    [
        ((1080, 1920), (720, 1280)),
        ((4000, 3000), (1280, 960)),
        # Small photos are not enlarged
        ((1000, 750), (1000, 750)),
        # 1081 shrinks to 721.04, the nearest even number is 722
        ((1081, 1919), (722, 1280)),
    ],
)
def test_frame_is_the_first_photo_within_1280_with_even_sides(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    photo_size: tuple[int, int],
    expected: tuple[int, int],
) -> None:
    video = _build(
        monkeypatch,
        tmp_path,
        FakeFfmpeg(),
        photos=2,
        photo_size=photo_size,
        audio_seconds=10,
    )

    assert video is not None
    assert (video.width, video.height) == expected
