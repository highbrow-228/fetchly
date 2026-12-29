# Standard library imports
import asyncio
import json
from pathlib import Path
from typing import Any, Optional

# Third-party imports
import pytest

# Local imports
from fetchly.extractors.enums import MediaKind
from fetchly.extractors.gallerydl import GalleryDlExtractor
from fetchly.extractors.models import (
    ExtractorOptions,
    MediaResult,
    ProcessOutput,
)
from fetchly.extractors.workspace import Workspace

_POST = "https://www.tiktok.com/@user/photo/7412345678901234567"
_STORY = {"story": {"ExpiredAt": "1798542578000", "IsOfficial": False}}
_ORDINARY = {"desc": "Weekend in the mountains"}
_PROBED = {
    ".jpg": {"streams": [{"width": 1080, "height": 1920}], "format": {}},
    ".mp3": {"streams": [], "format": {"duration": "12.0"}},
    ".mp4": {
        "streams": [{"width": 576, "height": 1024}],
        "format": {"duration": "8.0"},
    },
}


def _write_output(command: list[str]) -> None:
    Path(command[-1]).write_bytes(b"video")


class FakeTools:
    """Stands in for gallery-dl, ffprobe and ffmpeg; keeps their commands."""

    def __init__(
        self,
        downloads: list[str],
        *,
        metadata: Optional[dict[str, Any]] = None,
    ) -> None:
        self._downloads = downloads
        self._metadata = metadata
        self.commands: list[list[str]] = []

    async def run_process(
        self, command: list[str], timeout_seconds: float, tool: str = ""
    ) -> ProcessOutput:
        self.commands.append(command)

        match command[0]:
            case "ffprobe":
                stdout = json.dumps(_PROBED[Path(command[-1]).suffix])
                return ProcessOutput(returncode=0, stdout=stdout, stderr="")
            case "ffmpeg":
                _write_output(command)
                return ProcessOutput(returncode=0, stdout="", stderr="")

        workdir = Path(command[command.index("--directory") + 1])
        paths = [workdir / name for name in self._downloads]
        for path in paths:
            path.write_bytes(b"media")
            if self._metadata is not None:
                sidecar = path.with_name(f"{path.name}.json")
                sidecar.write_text(json.dumps(self._metadata))

        return ProcessOutput(
            returncode=0,
            stdout="\n".join(str(path) for path in paths),
            stderr="",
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


def test_photos_are_returned_as_photos_with_the_sound_beside_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # As many photos as the limit allows, the sound is the file past it
    # A story, as its photos are the ones made into a video later
    tools = FakeTools(
        ["01.jpg", "02.jpg", "03.jpg", "sound.mp3"], metadata=_STORY
    )

    result = _extract(monkeypatch, tmp_path, tools)

    assert _sent(result) == [
        (MediaKind.PHOTO, "01.jpg"),
        (MediaKind.PHOTO, "02.jpg"),
        (MediaKind.PHOTO, "03.jpg"),
    ]
    assert result.sound == result.workdir / "sound.mp3"
    assert tools.ffmpeg_runs() == 0


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [(_STORY, True), (_ORDINARY, False), (None, False)],
    ids=["story", "ordinary post", "no metadata"],
)
def test_post_is_a_story_only_when_its_metadata_has_the_story_block(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    metadata: Optional[dict[str, Any]],
    expected: bool,
) -> None:
    tools = FakeTools(["01.jpg", "sound.mp3"], metadata=metadata)

    result = _extract(monkeypatch, tmp_path, tools)

    assert result.is_story is expected


def test_photos_over_the_limit_are_cut_and_have_no_sound(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tools = FakeTools(["01.jpg", "02.jpg", "03.jpg", "04.jpg"])

    result = _extract(monkeypatch, tmp_path, tools)

    assert _sent(result) == [
        (MediaKind.PHOTO, "01.jpg"),
        (MediaKind.PHOTO, "02.jpg"),
        (MediaKind.PHOTO, "03.jpg"),
    ]
    assert result.sound is None


def test_video_and_photo_of_one_post_are_returned_in_post_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tools = FakeTools(["01.jpg", "02.mp4", "sound.mp3"])

    result = _extract(monkeypatch, tmp_path, tools)

    assert _sent(result) == [
        (MediaKind.PHOTO, "01.jpg"),
        (MediaKind.VIDEO, "02.mp4"),
    ]
