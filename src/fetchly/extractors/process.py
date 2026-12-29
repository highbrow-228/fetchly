# Standard library imports
import asyncio
import contextlib
import os
import signal
from typing import Optional

# Local imports
from fetchly.extractors.errors import ExtractionTimeoutError
from fetchly.extractors.models import ProcessOutput


async def run_process(
    command: list[str],
    timeout_seconds: float,
    *,
    tool: Optional[str] = None,
) -> ProcessOutput:
    """Run a command; a timeout or cancellation kills its process group.

    `tool` names the command in the timeout error; None = its executable,
    which for yt-dlp and gallery-dl is the Python interpreter.
    """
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
        raise ExtractionTimeoutError(tool or command[0]) from error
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
