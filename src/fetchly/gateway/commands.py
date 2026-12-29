# Standard library imports
from datetime import UTC, datetime, timedelta

# Third-party imports
from aiogram.types import Message

# Local imports
from fetchly.db import DownloadRepository
from fetchly.db.models import PlatformStats
from fetchly.gateway.config import gateway_settings
from fetchly.gateway.texts import HELP_TEXT
from fetchly.queue import JobQueue


async def send_help(message: Message) -> None:
    await message.answer(HELP_TEXT)


class StatsCommand:
    def __init__(self, downloads: DownloadRepository, queue: JobQueue) -> None:
        self._downloads = downloads
        self._queue = queue

    async def __call__(self, message: Message) -> None:
        hours = gateway_settings.stats_window_hours
        stats = await self._downloads.stats_since(
            datetime.now(UTC) - timedelta(hours=hours)
        )
        lines = [
            f"Статистика за {hours} год:",
            *(_format(row) for row in stats),
        ]

        if not stats:
            lines.append("завантажень не було")

        lines.append(f"Черга: {await self._queue.length()}")
        lines.append(f"Мертві задачі: {await self._queue.dead_length()}")
        await message.answer("\n".join(lines))


def _format(row: PlatformStats) -> str:
    success = round(100 * row.succeeded / row.total)
    cached = round(100 * row.from_cache / row.total)

    return (
        f"{row.platform}: {row.total}, успішних {success}%, з кешу {cached}%"
    )
