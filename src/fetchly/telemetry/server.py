# Standard library imports
import asyncio
from collections.abc import Awaitable, Callable, Mapping

# Third-party imports
import structlog
from aiohttp import web
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

# Local imports
from fetchly.telemetry.config import telemetry_settings
from fetchly.telemetry.metrics import Metrics

log = structlog.stdlib.get_logger(__name__)

type BeforeScrape = Callable[[], Awaitable[None]]
# Raises when the part it looks at is unavailable
type ReadinessCheck = Callable[[], Awaitable[object]]


def add_telemetry_routes(
    app: web.Application,
    metrics: Metrics,
    refresh: BeforeScrape,
    checks: Mapping[str, ReadinessCheck],
) -> None:
    """/metrics, /healthz and /readyz.

    /healthz says the process is alive and never looks further, so a lost
    database does not restart the container. /readyz runs `checks` and
    answers 503 with the names of the parts that failed.
    """

    async def scrape(_: web.Request) -> web.Response:
        await refresh()
        body = generate_latest(metrics.registry)

        return web.Response(
            body=body, headers={"Content-Type": CONTENT_TYPE_LATEST}
        )

    async def health(_: web.Request) -> web.Response:
        return web.Response(text="ok")

    async def ready(_: web.Request) -> web.Response:
        failed = [
            name
            for name, check in checks.items()
            if not await _passes(name, check)
        ]
        if failed:
            return web.json_response(
                {"detail": "not ready: " + ", ".join(failed)}, status=503
            )

        return web.json_response({"status": "ready"})

    app.router.add_get("/metrics", scrape)
    app.router.add_get("/healthz", health)
    app.router.add_get("/readyz", ready)


async def _passes(name: str, check: ReadinessCheck) -> bool:
    try:
        async with asyncio.timeout(
            telemetry_settings.readiness_timeout_seconds
        ):
            await check()
    except Exception as error:
        log.warning(
            "readiness_check_failed", part=name, error=type(error).__name__
        )
        return False

    return True


async def start_site(app: web.Application, port: int) -> web.AppRunner:
    runner = web.AppRunner(app)
    await runner.setup()

    try:
        await web.TCPSite(runner, host="0.0.0.0", port=port).start()
    except BaseException:
        # A taken port, the caller never gets the runner to clean up
        await runner.cleanup()
        raise

    return runner
