# Standard library imports
import asyncio
import json
from pathlib import Path
from typing import Optional

# Third-party imports
import pytest

# Local imports
from fetchly.extractors.enums import MediaKind
from fetchly.extractors.errors import ExtractionTimeoutError
from fetchly.extractors.gallerydl import GalleryDlExtractor
from fetchly.extractors.models import (
    ExtractorOptions,
    MediaResult,
    ProcessOutput,
)
from fetchly.extractors.workspace import Workspace

_POST = "https://www.tiktok.com/@user/photo/7412345678901234567"
_PROBED = {
    ".jpg": {"streams": [{"width": 1080, "height": 1920}], "format": {}},
    ".mp3": {"streams": [], "format": {"duration": "12.0"}},
    ".mp4": {
        "streams": [{"width": 576, "height": 1024}],
        "format": {"duration": "8.0"},
    },
}


class FakeTools:
    """Stands in for gallery-dl, ffprobe and ffmpeg; keeps their commands."""

    def __init__(
        self,
        downloads: list[str],
        *,
        ffmpeg_returncode: int = 0,
        ffmpeg_error: Optional[Exception] = None,
    ) -> None:
        self._downloads = downloads
        self._ffmpeg_returncode = ffmpeg_returncode
        self._ffmpeg_error = ffmpeg_error
        self.commands: list[list[str]] = []

    async def run_process(
        self, command: list[str], timeout_seconds: float
    ) -> ProcessOutput:
        self.commands.append(command)

        match command[0]:
            case "ffprobe":
                stdout = json.dumps(_PROBED[Path(command[-1]).suffix])
                return ProcessOutput(returncode=0, stdout=stdout, stderr="")
            case "ffmpeg":
                return self._ffmpeg(command)

        workdir = Path(command[command.index("--directory") + 1])
        paths = [workdir / name for name in self._downloads]
        for path in paths:
            path.write_bytes(b"media")

        return ProcessOutput(
            returncode=0,
            stdout="\n".join(str(path) for path in paths),
            stderr="",
        )

    def _ffmpeg(self, command: list[str]) -> ProcessOutput:
        if self._ffmpeg_error is not None:
            raise self._ffmpeg_error

        if self._ffmpeg_returncode == 0:
            Path(command[-1]).write_bytes(b"video")

        return ProcessOutput(
            returncode=self._ffmpeg_returncode, stdout="", stderr=""
        )

    def ffmpeg_runs(self) -> int:
        return sum(command[0] == "ffmpeg" for command in self.commands)


def _extract(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tools: FakeTools
) -> MediaResult:
    for module in ("gallerydl", "slideshow", "probe"):
        monkeypatch.setattr(
            f"fetchly.extractors.{module}.run_process", tools.run_process
        )

    options = ExtractorOptions(
        timeout_seconds=30,
        max_bytes=50_000_000,
        max_duration_seconds=900,
        max_height=1080,
        max_items=3,
        proxies={},
    )
    extractor = GalleryDlExtractor(
        options, Workspace(tmp_path / "work", tmp_path / "cookies")
    )

    return asyncio.run(extractor.extract(_POST))


def _sent(result: MediaResult) -> list[tuple[MediaKind, str]]:
    return [(item.kind, item.path.name) for item in result.items]


def test_one_file_more_than_the_limit_is_asked_for_the_sound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tools = FakeTools(["01.jpg"])

    _extract(monkeypatch, tmp_path, tools)

    command = tools.commands[0]
    # max_items is 3
    assert command[command.index("--range") + 1] == "1-4"


def test_photos_with_sound_become_one_video_of_every_photo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # As many photos as the limit allows, the sound is the file past it
    tools = FakeTools(["01.jpg", "02.jpg", "03.jpg", "sound.mp3"])

    result = _extract(monkeypatch, tmp_path, tools)

    first_step = next(
        command for command in tools.commands if command[0] == "ffmpeg"
    )
    shown = [
        Path(first_step[index + 1]).name
        for index, word in enumerate(first_step)
        if word == "-i"
    ]
    # 12 s of sound is longer than one 9 s round of three photos
    assert [(item.kind, item.duration) for item in result.items] == [
        (MediaKind.VIDEO, 12)
    ]
    assert shown == ["01.jpg", "02.jpg", "03.jpg"]


def test_photos_over_the_limit_are_cut_and_stay_photos_without_sound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tools = FakeTools(["01.jpg", "02.jpg", "03.jpg", "04.jpg"])

    result = _extract(monkeypatch, tmp_path, tools)

    assert _sent(result) == [
        (MediaKind.PHOTO, "01.jpg"),
        (MediaKind.PHOTO, "02.jpg"),
        (MediaKind.PHOTO, "03.jpg"),
    ]
    assert tools.ffmpeg_runs() == 0


@pytest.mark.parametrize(
    "tools",
    [
        FakeTools(["01.jpg", "02.jpg", "sound.mp3"], ffmpeg_returncode=1),
        FakeTools(
            ["01.jpg", "02.jpg", "sound.mp3"],
            ffmpeg_error=ExtractionTimeoutError("ffmpeg"),
        ),
        FakeTools(
            ["01.jpg", "02.jpg", "sound.mp3"],
            ffmpeg_error=FileNotFoundError("ffmpeg"),
        ),
    ],
    ids=["ffmpeg fails", "ffmpeg times out", "ffmpeg is missing"],
)
def test_photos_are_sent_as_they_are_when_the_video_cannot_be_built(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, tools: FakeTools
) -> None:
    result = _extract(monkeypatch, tmp_path, tools)

    assert _sent(result) == [
        (MediaKind.PHOTO, "01.jpg"),
        (MediaKind.PHOTO, "02.jpg"),
    ]


def test_post_with_a_video_among_the_photos_is_left_untouched(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tools = FakeTools(["01.jpg", "02.mp4", "sound.mp3"])

    result = _extract(monkeypatch, tmp_path, tools)

    assert _sent(result) == [
        (MediaKind.PHOTO, "01.jpg"),
        (MediaKind.VIDEO, "02.mp4"),
    ]
    assert tools.ffmpeg_runs() == 0
