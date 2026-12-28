# Standard library imports
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Optional

# Local imports
from fetchly.extractors.caption import build_caption, from_gallery_dl
from fetchly.extractors.enums import MediaKind
from fetchly.extractors.errors import (
    ExtractionError,
    ExtractionFailedError,
    ExtractionTimeoutError,
    LoginRequiredError,
    MediaTooLargeError,
    MediaTooLongError,
    NoMediaError,
)
from fetchly.extractors.models import (
    ExtractorOptions,
    MediaItem,
    MediaResult,
    ProcessOutput,
)
from fetchly.extractors.options import (
    PHOTO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    failure,
)
from fetchly.extractors.probe import probe_video
from fetchly.extractors.process import run_process
from fetchly.extractors.slideshow import AUDIO_EXTENSIONS, build_slideshow
from fetchly.extractors.workspace import Workspace
from fetchly.links import detect_platform
from fetchly.links.enums import Platform

# gallery-dl exit status is a bit mask
# 16 = authentication/authorization error
_EXIT_AUTH = 16
# Only these extractor modules are loaded, so a post cannot hand the tool off
# to another site
_MODULES = "tiktok,instagram,twitter,reddit,facebook"
# Longest one ffmpeg step of a slideshow may take
# past it the photos are sent as they are
_SLIDESHOW_TIMEOUT_SECONDS = 120


class GalleryDlExtractor:
    name = "gallery-dl"

    def __init__(
        self, options: ExtractorOptions, workspace: Workspace
    ) -> None:
        self._options = options
        self._workspace = workspace

    def supports(self, url: str) -> bool:
        return detect_platform(url) not in (None, Platform.YOUTUBE)

    async def extract(self, url: str) -> MediaResult:
        platform = detect_platform(url)
        if platform is None:
            raise NoMediaError(self.name)

        workdir = await self._workspace.create()

        try:
            command = await self._command(url, platform, workdir)
            output = await run_process(command, self._options.timeout_seconds)
            paths = _downloaded(output)
            items = [
                item for path in paths if (item := await self._item(path))
            ]
            if not items:
                raise self._failure(output)

            items = items[: self._options.max_items]

            items = await self._with_sound(items, paths)

            caption = build_caption(
                platform, from_gallery_dl(platform, _metadata(paths[0]))
            )
            # gallery-dl has no uniform media id
            # the link itself identifies the post
            media_id = hashlib.sha256(url.encode()).hexdigest()[:32]

            return MediaResult(
                platform=platform,
                media_id=media_id,
                extractor=self.name,
                items=items,
                workdir=workdir,
                caption=caption,
            )
        except BaseException:
            await self._workspace.discard(workdir)
            raise

    async def _command(
        self, url: str, platform: Platform, workdir: Path
    ) -> list[str]:
        options = self._options

        command = [
            sys.executable, "-m", "gallery_dl",
            "--config-ignore",
            "--option", f"extractor.modules={_MODULES}",
            "--directory", str(workdir),
            # One more than the limit, for the sound of a slideshow
            "--range", f"1-{options.max_items + 1}",
            "--filesize-max", str(options.max_bytes),
            "--write-metadata",
        ]  # fmt: skip

        if proxy := options.proxies.get(platform):
            command += ["--proxy", proxy]

        if cookies := await self._workspace.cookies(platform, workdir):
            command += ["--cookies", str(cookies)]

        return [*command, "--", url]

    async def _item(self, path: Path) -> Optional[MediaItem]:
        suffix = path.suffix.lower()
        if suffix in PHOTO_EXTENSIONS:
            return MediaItem(kind=MediaKind.PHOTO, path=path)

        if suffix not in VIDEO_EXTENSIONS:
            # Not media to send, like the audio track of a slideshow
            # _with_sound picks that one up
            return None

        info = await probe_video(path, self._options.timeout_seconds)
        if (
            info.duration is not None
            and info.duration > self._options.max_duration_seconds
        ):
            raise MediaTooLongError(self.name)

        return MediaItem(
            kind=MediaKind.VIDEO,
            path=path,
            width=info.width,
            height=info.height,
            duration=info.duration,
        )

    async def _with_sound(
        self, items: list[MediaItem], paths: list[Path]
    ) -> list[MediaItem]:
        """Photos that came with a sound track become one video; if that fails,
        stay photos.
        """
        audio = next(
            (
                path
                for path in paths
                if path.suffix.lower() in AUDIO_EXTENSIONS
            ),
            None,
        )
        if audio is None or any(
            item.kind is not MediaKind.PHOTO for item in items
        ):
            return items

        try:
            video = await build_slideshow(
                [item.path for item in items],
                audio,
                max_seconds=self._options.max_duration_seconds,
                timeout_seconds=min(
                    self._options.timeout_seconds, _SLIDESHOW_TIMEOUT_SECONDS
                ),
            )
        except (ExtractionTimeoutError, OSError):
            # The photos are downloaded already, better them than nothing
            return items

        return [video] if video else items

    def _failure(self, output: ProcessOutput) -> ExtractionError:
        if "larger than allowed maximum" in output.text:
            return MediaTooLargeError(self.name)

        error = failure(self.name, output.returncode, output.text)
        if (
            type(error) is ExtractionFailedError
            and output.returncode & _EXIT_AUTH
        ):
            return LoginRequiredError(
                self.name, error.returncode, error.detail
            )

        return error


def _downloaded(output: ProcessOutput) -> list[Path]:
    """gallery-dl prints one file path per line, in post order."""
    paths = (
        Path(line.removeprefix("# ").strip())
        for line in output.stdout.splitlines()
    )
    return [path for path in paths if path.is_absolute() and path.is_file()]


def _metadata(path: Path) -> dict[str, Any]:
    """--write-metadata puts `<file>.json` next to every downloaded file."""
    sidecar = path.with_name(path.name + ".json")
    if not sidecar.is_file():
        return {}

    data = json.loads(sidecar.read_text())

    return data if isinstance(data, dict) else {}
