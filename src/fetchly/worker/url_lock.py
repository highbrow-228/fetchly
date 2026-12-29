# Standard library imports
import asyncio
import contextlib
from collections.abc import AsyncIterator

# Third-party imports
import structlog
from redis.asyncio import Redis
from redis.asyncio.lock import Lock
from redis.exceptions import LockNotOwnedError, RedisError

# Local imports
from fetchly.domain.digest import url_digest
from fetchly.queue.models import Job
from fetchly.worker.errors import LockTimeoutError

log = structlog.stdlib.get_logger(__name__)


class UrlLock:
    """Lets one worker at a time download a link, so the others find it in
    the cache.
    """

    def __init__(
        self, redis: Redis, *, ttl_seconds: int, wait_seconds: int
    ) -> None:
        self._redis = redis
        self._ttl = ttl_seconds
        self._wait = wait_seconds

    @contextlib.asynccontextmanager
    async def hold(self, job: Job) -> AsyncIterator[None]:
        """Hold the link of the job for the length of the block.

        Raises LockTimeoutError if another worker still holds it after the
        wait.
        """
        lock = self._redis.lock(
            "fetchly:lock:" + url_digest(job.url),
            timeout=self._ttl,
            blocking_timeout=self._wait,
        )

        if not await lock.acquire():
            raise LockTimeoutError

        renewal = asyncio.create_task(self._keep(lock, job))

        try:
            yield
        finally:
            renewal.cancel()

            # The job is done either way and the lock expires
            with contextlib.suppress(RedisError):
                await lock.release()

    async def _keep(self, lock: Lock, job: Job) -> None:
        """Renew the lock for as long as the job runs.

        Its lifetime is short, so the link of a dead worker is free soon; a
        job may take longer than that.
        """
        while True:
            await asyncio.sleep(self._ttl / 3)

            try:
                await lock.reacquire()
            except LockNotOwnedError:
                # Another worker may download the link now
                # the job goes on, at worst the media is sent twice
                log.warning("url_lock_lost", platform=job.platform.value)
                return
            except RedisError as error:
                log.warning(
                    "url_lock_renewal_failed",
                    platform=job.platform.value,
                    error=type(error).__name__,
                )
