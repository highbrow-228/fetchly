# Standard library imports
import asyncio
import shutil
import tempfile
import time
from pathlib import Path
from typing import Optional

# Local imports
from fetchly.domain.enums import Platform
from fetchly.extractors.config import extractors_settings


class Workspace:
    def __init__(self, root: Path, cookies_dir: Path) -> None:
        self._root = root
        self._cookies_dir = cookies_dir

    async def create(self) -> Path:
        return await asyncio.to_thread(self._create)

    async def cookies(
        self, platform: Platform, workdir: Path
    ) -> Optional[Path]:
        """Private copy of the platform cookie file (tools rewrite it), if one
        exists.
        """
        return await asyncio.to_thread(self._copy_cookies, platform, workdir)

    async def discard(self, workdir: Path) -> None:
        await asyncio.to_thread(shutil.rmtree, workdir, True)

    async def purge_stale(self, max_age_seconds: int) -> None:
        """Remove directories left behind by workers that were killed
        mid-download.
        """
        await asyncio.to_thread(self._purge, time.time() - max_age_seconds)

    def _create(self) -> Path:
        self._root.mkdir(parents=True, exist_ok=True)
        workdir = Path(
            tempfile.mkdtemp(
                prefix=extractors_settings.workdir_prefix, dir=self._root
            )
        )
        workdir.chmod(
            0o755
            # The Bot API server runs as another user and must read it
        )

        return workdir

    def _copy_cookies(
        self, platform: Platform, workdir: Path
    ) -> Optional[Path]:
        source = self._cookies_dir / f"{platform.value}.txt"
        if not source.is_file():
            return None

        target = workdir / "cookies.txt"
        shutil.copyfile(source, target)
        target.chmod(0o600)

        return target

    def _purge(self, older_than: float) -> None:
        # The first job creates the root
        if not self._root.is_dir():
            return

        # Not glob: the prefix comes from the settings and is literal text
        for workdir in self._root.iterdir():
            if not workdir.name.startswith(extractors_settings.workdir_prefix):
                continue

            try:
                modified = workdir.stat().st_mtime
            except FileNotFoundError:
                # Its job has just finished, or another worker purged it
                continue

            if modified < older_than:
                shutil.rmtree(workdir, ignore_errors=True)
