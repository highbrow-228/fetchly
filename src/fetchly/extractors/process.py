# Standard library imports
import asyncio
import contextlib
import os
import signal

# Local imports
from fetchly.extractors.errors import ExtractionTimeoutError
from fetchly.extractors.models import ProcessOutput


async def run_process(
    command: list[str], timeout_seconds: float
) -> ProcessOutput:
    """Run a command; a timeout or cancellation kills its process group."""
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        # Own process group, so children like ffmpeg die with it
        start_new_session=True,
    )

    try:
        async with asyncio.timeout(timeout_seconds):
            stdout, stderr = await process.communicate()
    except TimeoutError as error:
        raise ExtractionTimeoutError(command[0]) from error
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)

            await process.wait()

    return ProcessOutput(
        returncode=process.returncode or 0,
        stdout=stdout.decode(errors="replace"),
        stderr=stderr.decode(errors="replace"),
    )
