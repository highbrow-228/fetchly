# Standard library imports
from abc import ABC, abstractmethod
from pathlib import Path

# Local imports
from fetchly.domain.enums import Platform
from fetchly.extractors.errors import NoMediaError
from fetchly.extractors.models import (
    ExtractorOptions,
    MediaResult,
    ProcessOutput,
)
from fetchly.extractors.process import run_process
from fetchly.extractors.workspace import Workspace
from fetchly.links import detect_platform


class ToolExtractor(ABC):
    """An extractor that runs a command-line downloader in a workdir of its
    own.

    A subclass names the tool, builds its arguments and reads what the run
    left behind. The workdir, the proxy and the cookies of the platform, the
    run itself and the cleanup after a failure are the same for every tool.
    """

    name: str

    def __init__(
        self, options: ExtractorOptions, workspace: Workspace
    ) -> None:
        self._options = options
        self._workspace = workspace

    def supports(self, url: str) -> bool:
        return detect_platform(url) is not None

    async def extract(self, url: str) -> MediaResult:
        platform = detect_platform(url)
        if platform is None:
            raise NoMediaError(self.name)

        workdir = await self._workspace.create()

        try:
            command = self._arguments(workdir)

            proxy = self._options.proxies.get(platform)
            if proxy is not None and proxy.get_secret_value():
                command += ["--proxy", proxy.get_secret_value()]

            if cookies := await self._workspace.cookies(platform, workdir):
                command += ["--cookies", str(cookies)]

            output = await run_process(
                [*command, "--", url],
                self._options.timeout_seconds,
                tool=self.name,
            )

            return await self._read(url, platform, workdir, output)
        except BaseException:
            await self._workspace.discard(workdir)
            raise

    @abstractmethod
    def _arguments(self, workdir: Path) -> list[str]:
        """The command that downloads into `workdir`, without the proxy, the
        cookies and the link.
        """

    @abstractmethod
    async def _read(
        self,
        url: str,
        platform: Platform,
        workdir: Path,
        output: ProcessOutput,
    ) -> MediaResult:
        """The media the run left in `workdir`, or the error that says why
        there is none.
        """
