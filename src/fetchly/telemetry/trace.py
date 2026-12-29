# Standard library imports
import contextlib
import json
from collections.abc import Iterator
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, Optional

# Third-party imports
from structlog.types import EventDict, WrappedLogger

# Local imports
from fetchly.telemetry.config import telemetry_settings
from fetchly.telemetry.models import LogEvent

# Kept beside the fields of an event, not among them
_OWN_COLUMNS = ("event", "level", "timestamp", "logger", "job_id", "attempt")
_trace: ContextVar[Optional[list[LogEvent]]] = ContextVar(
    "fetchly_job_trace", default=None
)


@contextlib.contextmanager
def job_trace() -> Iterator[list[LogEvent]]:
    """Collect every structlog event logged inside the block.

    The list fills up while the block runs, in the order of the log calls.
    Tasks started inside the block add to the same list.
    """
    events: list[LogEvent] = []
    token = _trace.set(events)

    try:
        yield events
    finally:
        _trace.reset(token)


def collect_trace(
    _: WrappedLogger, method: str, event_dict: EventDict
) -> EventDict:
    """structlog processor: copies the event into the trace of the job that
    is running, if any, and passes it on unchanged.
    """
    events = _trace.get()
    if (
        events is not None
        and len(events) < telemetry_settings.trace_max_events
    ):
        fields = {
            key: _as_json(value)
            for key, value in event_dict.items()
            if key not in _OWN_COLUMNS
        }
        events.append(
            LogEvent(
                at=datetime.now(UTC),
                # log.exception calls the method "exception", the level is
                # still error
                level=str(event_dict.get("level", method)),
                event=str(event_dict.get("event")),
                fields=fields,
            )
        )

    return event_dict


def _as_json(value: Any) -> Any:
    """The value as it would be printed to the log; long texts are cut."""
    plain = json.loads(json.dumps(value, default=str))
    if isinstance(plain, str):
        return plain[: telemetry_settings.trace_max_value_length]

    return plain
