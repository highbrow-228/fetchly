# Standard library imports
import asyncio
import contextlib
from collections.abc import Awaitable
from typing import Union

# Third-party imports
import structlog

# Local imports
from fetchly.db import DownloadRepository, JobEventRepository
from fetchly.extractors.workspace import Workspace

log = structlog.stdlib.get_logger(__name__)


class Maintenance:
    def __init__(
        self,
        downloads: DownloadRepository,
        events: JobEventRepository,
        workspace: Workspace,
        *,
        interval_seconds: int,
        stale_seconds: int,
        downloads_keep_months: int,
        events_keep_months: int,
    ) -> None:
        self._downloads = downloads
        self._events = events
        self._workspace = workspace
        self._interval = interval_seconds
        self._stale = stale_seconds
        self._downloads_keep_months = downloads_keep_months
        self._events_keep_months = events_keep_months

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            # The next round is hours away
            # one failed step must not cost the others theirs
            await self._step(
                "download_partitions", self._downloads.ensure_partitions()
            )
            await self._step(
                "event_partitions", self._events.ensure_partitions()
            )
            await self._step(
                "workdirs", self._workspace.purge_stale(self._stale)
            )
            await self._step(
                "download_retention",
                self._expire(self._downloads, self._downloads_keep_months),
            )
            await self._step(
                "event_retention",
                self._expire(self._events, self._events_keep_months),
            )

            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), self._interval)

    async def _expire(
        self,
        table: Union[DownloadRepository, JobEventRepository],
        keep_months: int,
    ) -> None:
        # 0 keeps everything
        if keep_months == 0:
            return

        if dropped := await table.drop_old_partitions(keep_months):
            log.info("partitions_dropped", partitions=dropped)

    async def _step(self, name: str, work: Awaitable[None]) -> None:
        try:
            await work
        except Exception:
            log.exception("maintenance_failed", step=name)
