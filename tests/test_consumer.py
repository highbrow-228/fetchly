# Standard library imports
import asyncio
from typing import Any, Optional, Union

# Third-party imports
import pytest
from structlog.testing import capture_logs

# Local imports
from fetchly.extractors.enums import Result
from fetchly.extractors.errors import (
    ExtractionError,
    ExtractionFailedError,
    NoMediaError,
)
from fetchly.links.enums import Platform
from fetchly.queue.models import Delivery, Job
from fetchly.worker.consumer import Consumer
from fetchly.worker.models import Outcome


class FakeQueue:
    """Hands out one delivery, then stops the consumer; keeps what was done
    with the delivery.
    """

    def __init__(self, delivery: Delivery, stop: asyncio.Event) -> None:
        self._waiting = [delivery]
        self._stop = stop
        self.calls: list[tuple[object, ...]] = []

    async def next(self) -> Optional[Delivery]:
        if not self._waiting:
            self._stop.set()
            return None

        return self._waiting.pop()

    async def retry(self, delivery: Delivery, delay_seconds: float) -> None:
        self.calls.append(("retry", delivery.id, delay_seconds))

    async def bury(self, delivery: Delivery) -> None:
        self.calls.append(("bury", delivery.id))

    async def ack(self, delivery: Delivery) -> None:
        self.calls.append(("ack", delivery.id))

    async def heartbeat(self, delivery: Delivery) -> None:
        return None


class FailingProcessor:
    def __init__(self, error: Exception) -> None:
        self._error = error

    async def process(self, job: Job) -> Outcome:
        raise self._error


class FakeReporter:
    def __init__(self) -> None:
        self.outcomes: list[Outcome] = []

    async def report(self, job: Job, outcome: Outcome) -> None:
        self.outcomes.append(outcome)


class FakeEvents:
    async def record(self, **attempt: Any) -> None:
        return None


class BrokenEvents:
    async def record(self, **attempt: Any) -> None:
        raise ConnectionError("database is down")


def _consume(
    error: Exception,
    *,
    attempt: int,
    max_attempts: int,
    events: Union[FakeEvents, BrokenEvents, None] = None,
) -> tuple[list[tuple[object, ...]], list[Outcome]]:
    """What the consumer did with a job that failed with the error on the given
    attempt: the queue calls and the reported outcomes.
    """
    job = Job(
        chat_id=-1001,
        chat_type="supergroup",
        message_id=7,
        platform=Platform.TIKTOK,
        url="https://www.tiktok.com/@user/video/7412345678901234567",
        attempt=attempt,
    )
    reporter = FakeReporter()

    async def consume() -> list[tuple[object, ...]]:
        stop = asyncio.Event()
        queue = FakeQueue(Delivery(id="5-0", job=job, deliveries=1), stop)
        consumer = Consumer(
            queue,
            FailingProcessor(error),
            reporter,
            events or FakeEvents(),
            max_attempts=max_attempts,
            heartbeat_seconds=3600,
            idle_seconds=0,
        )
        await consumer.run(stop)

        return queue.calls

    return asyncio.run(consume()), reporter.outcomes


@pytest.mark.parametrize(
    ("attempt", "delay_seconds"),
    [(1, 10), (2, 60), (3, 300), (4, 300), (5, 300)],
)
def test_retryable_failure_is_queued_again_with_a_growing_delay(
    attempt: int, delay_seconds: int
) -> None:
    calls, outcomes = _consume(
        ExtractionError("yt-dlp"), attempt=attempt, max_attempts=6
    )

    assert calls == [("retry", "5-0", delay_seconds)]
    assert outcomes == []


def test_retryable_failure_on_the_last_attempt_is_buried_and_reported() -> (
    None
):
    calls, outcomes = _consume(
        ExtractionError("yt-dlp"), attempt=4, max_attempts=4
    )

    assert calls == [("bury", "5-0")]
    assert [outcome.result for outcome in outcomes] == [Result.FAILED]


def test_failure_not_worth_retrying_is_reported_at_once() -> None:
    calls, outcomes = _consume(
        NoMediaError("gallery-dl"), attempt=1, max_attempts=4
    )

    assert calls == [("ack", "5-0")]
    assert [outcome.result for outcome in outcomes] == [Result.NO_MEDIA]


def test_helper_refusal_does_not_stop_the_retries() -> None:
    error = ExtractionError("yt-dlp")
    error.helper_refusal = "Помилка: відео недоступне"

    calls, outcomes = _consume(error, attempt=1, max_attempts=4)

    assert calls == [("retry", "5-0", 10)]
    assert outcomes == []


def test_helper_refusal_is_reported_once_the_retries_are_over() -> None:
    error = ExtractionError("yt-dlp")
    error.helper_refusal = "Помилка: відео недоступне"

    _, outcomes = _consume(error, attempt=4, max_attempts=4)

    assert [outcome.helper_refusal for outcome in outcomes] == [
        "Помилка: відео недоступне"
    ]


def test_reported_detail_has_one_line_per_tool() -> None:
    ytdlp = ExtractionFailedError(
        "yt-dlp", 1, "error: [tiktok] 741: unable to extract data"
    )
    gallerydl = NoMediaError("gallery-dl", 0, "[tiktok][error] region locked")
    # The registry lists every tool it tried on the error it raises
    gallerydl.attempts = [ytdlp, gallerydl]

    _, outcomes = _consume(gallerydl, attempt=1, max_attempts=4)

    assert [outcome.detail for outcome in outcomes] == [
        "yt-dlp: error: [tiktok] 741: unable to extract data\n"
        "gallery-dl: [tiktok][error] region locked"
    ]


@pytest.mark.parametrize(
    ("error", "expected_calls", "expected_results"),
    [
        (ExtractionError("yt-dlp"), [("retry", "5-0", 10)], []),
        (NoMediaError("yt-dlp"), [("ack", "5-0")], [Result.NO_MEDIA]),
    ],
    ids=["retried", "finished"],
)
def test_job_goes_on_as_usual_when_its_events_cannot_be_saved(
    error: Exception,
    expected_calls: list[tuple[object, ...]],
    expected_results: list[Result],
) -> None:
    with capture_logs() as logs:
        calls, outcomes = _consume(
            error, attempt=1, max_attempts=4, events=BrokenEvents()
        )

    assert calls == expected_calls
    assert [outcome.result for outcome in outcomes] == expected_results
    # consumer_error here would mean the failure left the job
    assert "consumer_error" not in [entry["event"] for entry in logs]
