# Standard library imports
import json
import sys
from pathlib import Path
from typing import Any, Optional

# Local imports
from fetchly.domain.digest import url_digest
from fetchly.domain.enums import MediaKind, Platform
from fetchly.extractors.caption import build_caption, from_gallery_dl
from fetchly.extractors.config import extractors_settings
from fetchly.extractors.errors import (
    ExtractionError,
    ExtractionFailedError,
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
from fetchly.extractors.options import failure
from fetchly.extractors.probe import probe_video
from fetchly.extractors.process import run_process
from fetchly.extractors.workspace import Workspace
from fetchly.links import detect_platform
from fetchly.platforms.registry import PROFILES


class GalleryDlExtractor:
    name = "gallery-dl"

    def __init__(
        self, options: ExtractorOptions, workspace: Workspace
    ) -> None:
        self._options = options
        self._workspace = workspace

    def supports(self, url: str) -> bool:
        platform = detect_platform(url)

        return (
            platform is not None
            and PROFILES[platform].gallery_dl_module is not None
        )

    async def extract(self, url: str) -> MediaResult:
        platform = detect_platform(url)
        if platform is None:
            raise NoMediaError(self.name)

        workdir = await self._workspace.create()

        try:
            command = await self._command(url, platform, workdir)
            output = await run_process(
                command,
                self._options.timeout_seconds,
                tool=self.name,
            )
            paths = _downloaded(output)
            items = [
                item for path in paths if (item := await self._item(path))
            ]
            if not items:
                raise self._failure(output)

            items = items[: self._options.max_items]

            metadata = _metadata(paths[0])
            caption = build_caption(
                platform, from_gallery_dl(platform, metadata)
            )
            # gallery-dl has no uniform media id
            # the link itself identifies the post
            media_id = url_digest(url)[:32]

            return MediaResult(
                platform=platform,
                media_id=media_id,
                extractor=self.name,
                items=items,
                workdir=workdir,
                caption=caption,
                sound=next(
                    (
                        path
                        for path in paths
                        if path.suffix.lower()
                        in extractors_settings.audio_extensions
                    ),
                    None,
                ),
                # TikTok puts a `story` block only into the post of a story
                is_story="story" in metadata,
            )
        except BaseException:
            await self._workspace.discard(workdir)
            raise

    async def _command(
        self, url: str, platform: Platform, workdir: Path
    ) -> list[str]:
        options = self._options
        # Only these are loaded, so a post cannot hand the tool off to
        # another site
        modules = ",".join(
            profile.gallery_dl_module
            for profile in PROFILES.values()
            if profile.gallery_dl_module
        )

        command = [
            sys.executable, "-m", "gallery_dl",
            "--config-ignore",
            "--option",
            f"extractor.modules={modules}",
            "--directory", str(workdir),
            # One more than the limit, for the sound of a slideshow
            "--range", f"1-{options.max_items + 1}",
            "--filesize-max", str(options.max_bytes),
            "--write-metadata",
        ]  # fmt: skip

        proxy = options.proxies.get(platform)
        if proxy is not None and proxy.get_secret_value():
            command += ["--proxy", proxy.get_secret_value()]

        if cookies := await self._workspace.cookies(platform, workdir):
            command += ["--cookies", str(cookies)]

        return [*command, "--", url]

    async def _item(self, path: Path) -> Optional[MediaItem]:
        suffix = path.suffix.lower()
        if suffix in extractors_settings.photo_extensions:
            return MediaItem(kind=MediaKind.PHOTO, path=path)

        if suffix not in extractors_settings.video_extensions:
            # Not media to send, like the sound track of a photo post
            # that one goes into MediaResult.sound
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

    def _failure(self, output: ProcessOutput) -> ExtractionError:
        if "larger than allowed maximum" in output.text:
            return MediaTooLargeError(self.name)

        error = failure(self.name, output.returncode, output.text)
        if (
            type(error) is ExtractionFailedError
            and output.returncode & extractors_settings.gallery_dl_exit_auth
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
