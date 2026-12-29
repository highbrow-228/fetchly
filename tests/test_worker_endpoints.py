# Standard library imports
import asyncio
from datetime import UTC, datetime
from typing import Any

# Third-party imports
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

# Local imports
from fetchly.db import JobEventRecord
from fetchly.db.models import JobEventFilter
from fetchly.worker.endpoints import add_job_routes

_AUTHORIZED = {"Authorization": "Bearer admin-secret"}


class FakeEvents:
    """Has one event; keeps the filters it was asked with."""

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []

    async def find(self, wanted: JobEventFilter) -> list[JobEventRecord]:
        self.asked.append(wanted.model_dump())

        return [
            JobEventRecord(
                at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
                job_id="job-1",
                attempt=2,
                chat_id=-1001,
                message_id=7,
                platform="instagram",
                url="https://www.instagram.com/stories/some_user/314159",
                level="warning",
                event="extractor_failed",
                fields={"tool": "yt-dlp"},
            )
        ]


def _get(
    events: FakeEvents,
    query: dict[str, str],
    headers: dict[str, str],
    *,
    admin_token: str = "admin-secret",
) -> tuple[int, Any]:
    """Status and JSON body of GET /events."""

    async def request() -> tuple[int, Any]:
        app = web.Application()
        add_job_routes(app, events, admin_token=admin_token)
        async with TestClient(TestServer(app)) as client:
            answer = await client.get("/events", params=query, headers=headers)

            return answer.status, await answer.json()

    return asyncio.run(request())


@pytest.mark.parametrize(
    ("admin_token", "headers"),
    [
        ("admin-secret", {}),
        ("admin-secret", {"Authorization": "Bearer other"}),
        ("admin-secret", {"Authorization": "admin-secret"}),
        ("", {"Authorization": "Bearer "}),
        ("", {}),
    ],
    ids=["none", "wrong", "no bearer", "both empty", "none configured"],
)
def test_events_are_refused_without_the_admin_token(
    admin_token: str, headers: dict[str, str]
) -> None:
    events = FakeEvents()

    status, body = _get(events, {}, headers, admin_token=admin_token)

    assert (status, list(body), events.asked) == (403, ["detail"], [])


# 2000 is the default of events_max_page_size
@pytest.mark.parametrize("limit", ["many", "", "0", "-1", "2001"])
def test_bad_limit_is_refused(limit: str) -> None:
    events = FakeEvents()

    status, body = _get(events, {"limit": limit}, _AUTHORIZED)

    assert (status, list(body), events.asked) == (400, ["detail"], [])


@pytest.mark.parametrize(
    ("query", "limit"),
    # Without a limit it is the default of events_page_size
    [({}, 200), ({"limit": "1"}, 1), ({"limit": "2000"}, 2000)],
)
def test_limit_reaches_the_search(query: dict[str, str], limit: int) -> None:
    events = FakeEvents()

    status, _ = _get(events, query, _AUTHORIZED)

    assert status == 200
    assert events.asked == [
        {
            "job_id": None,
            "url": None,
            "platform": None,
            "event": None,
            "level": None,
            "limit": limit,
        }
    ]


def test_events_matching_the_filters_are_returned() -> None:
    events = FakeEvents()
    query = {
        "job_id": "job-1",
        "url": "stories/some_user",
        "platform": "instagram",
        "event": "extractor_failed",
        "level": "warning",
        "limit": "5",
    }

    status, body = _get(events, query, _AUTHORIZED)

    assert events.asked == [
        {
            "job_id": "job-1",
            "url": "stories/some_user",
            "platform": "instagram",
            "event": "extractor_failed",
            "level": "warning",
            "limit": 5,
        }
    ]
    assert (status, body) == (
        200,
        {
            "events": [
                {
                    "at": "2026-01-02T03:04:05Z",
                    "job_id": "job-1",
                    "attempt": 2,
                    "chat_id": -1001,
                    "message_id": 7,
                    "platform": "instagram",
                    "url": (
                        "https://www.instagram.com/stories/some_user/314159"
                    ),
                    "level": "warning",
                    "event": "extractor_failed",
                    "fields": {"tool": "yt-dlp"},
                }
            ]
        },
    )
