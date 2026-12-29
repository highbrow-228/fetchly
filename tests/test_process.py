# Standard library imports
import asyncio
import sys
from pathlib import Path
from typing import Optional, Union

# Third-party imports
import pytest

# Local imports
from fetchly.extractors.errors import ExtractionTimeoutError
from fetchly.extractors.gallerydl import GalleryDlExtractor
from fetchly.extractors.models import ExtractorOptions, ProcessOutput
from fetchly.extractors.process import run_process
from fetchly.extractors.workspace import Workspace
from fetchly.extractors.ytdlp import YtDlpExtractor

_POST = "https://www.tiktok.com/@user/video/7412345678901234567"


async def _timed_out(
    command: list[str],
    timeout_seconds: float,
    *,
    tool: Optional[str] = None,
) -> ProcessOutput:
    """Stands in for a run_process whose command never ends."""
    raise ExtractionTimeoutError(tool or command[0])


def test_timeout_names_the_given_tool_and_not_the_interpreter() -> None:
    command = [sys.executable, "-c", "import time; time.sleep(30)"]

    with pytest.raises(ExtractionTimeoutError) as caught:
        asyncio.run(run_process(command, 0.2, tool="yt-dlp"))

    assert caught.value.tool == "yt-dlp"


def test_timeout_without_a_tool_names_the_executable() -> None:
    with pytest.raises(ExtractionTimeoutError) as caught:
        asyncio.run(run_process(["sleep", "30"], 0.2))

    assert caught.value.tool == "sleep"


@pytest.mark.parametrize(
    ("module", "extractor_class", "tool"),
    [
        ("ytdlp", YtDlpExtractor, "yt-dlp"),
        ("gallerydl", GalleryDlExtractor, "gallery-dl"),
    ],
)
def test_timeout_of_an_extractor_names_its_tool(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    module: str,
    extractor_class: type[Union[YtDlpExtractor, GalleryDlExtractor]],
    tool: str,
) -> None:
    monkeypatch.setattr(f"fetchly.extractors.{module}.run_process", _timed_out)
    options = ExtractorOptions(
        timeout_seconds=30,
        max_bytes=50_000_000,
        max_duration_seconds=900,
        max_height=1080,
        max_items=10,
        proxies={},
    )
    extractor = extractor_class(
        options, Workspace(tmp_path / "work", tmp_path / "cookies")
    )

    with pytest.raises(ExtractionTimeoutError) as caught:
        asyncio.run(extractor.extract(_POST))

    assert caught.value.tool == tool
