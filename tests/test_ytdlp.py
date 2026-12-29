# Standard library imports
import asyncio
import json
from pathlib import Path
from typing import Any

# Third-party imports
import pytest

# Local imports
from fetchly.extractors.enums import MediaKind
from fetchly.extractors.errors import NoMediaError
from fetchly.extractors.models import ExtractorOptions, ProcessOutput
from fetchly.extractors.workspace import Workspace
from fetchly.extractors.ytdlp import YtDlpExtractor

_PHOTO_POST = "https://www.tiktok.com/@user/photo/7412345678901234567"
_VIDEO_POST = "https://www.tiktok.com/@user/video/7412345678901234568"


def _extractor(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    entries: list[dict[str, Any]],
) -> YtDlpExtractor:
    """An extractor whose yt-dlp run leaves the given entries behind."""

    async def run_process(
        command: list[str], timeout_seconds: float, tool: str = ""
    ) -> ProcessOutput:
        workdir = Path(command[command.index("--paths") + 1])
        lines = []
        for entry in entries:
            path = workdir / entry["filepath"]
            path.write_bytes(b"media")
            lines.append(json.dumps(entry | {"filepath": str(path)}))

        (workdir / "meta.jsonl").write_text("\n".join(lines))

        return ProcessOutput(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("fetchly.extractors.ytdlp.run_process", run_process)
    options = ExtractorOptions(
        timeout_seconds=30,
        max_bytes=50_000_000,
        max_duration_seconds=900,
        max_height=1080,
        max_items=10,
        proxies={},
    )

    return YtDlpExtractor(
        options, Workspace(tmp_path / "work", tmp_path / "cookies")
    )


def _entry(name: str, vcodec: str) -> dict[str, Any]:
    return {
        "id": "7412345678901234567",
        "filepath": name,
        "vcodec": vcodec,
        "width": 576,
        "height": 1024,
        "duration": 15,
    }


def test_sound_remuxed_into_mp4_is_not_sent_as_video(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A photo post gives yt-dlp only its sound track
    extractor = _extractor(monkeypatch, tmp_path, [_entry("001.mp4", "none")])

    with pytest.raises(NoMediaError):
        asyncio.run(extractor.extract(_PHOTO_POST))


def test_video_with_a_picture_is_returned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    extractor = _extractor(monkeypatch, tmp_path, [_entry("001.mp4", "h264")])

    result = asyncio.run(extractor.extract(_VIDEO_POST))

    assert [
        (item.kind, item.path.name, item.width, item.height, item.duration)
        for item in result.items
    ] == [(MediaKind.VIDEO, "001.mp4", 576, 1024, 15)]


def test_sound_only_entry_among_videos_is_left_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    extractor = _extractor(
        monkeypatch,
        tmp_path,
        [_entry("001.mp4", "none"), _entry("002.mp4", "h264")],
    )

    result = asyncio.run(extractor.extract(_VIDEO_POST))

    assert [item.path.name for item in result.items] == ["002.mp4"]
