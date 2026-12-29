# Third-party imports
from aiohttp import web
from pydantic import ValidationError

# Local imports
from fetchly.db import JobEventRepository
from fetchly.db.models import JobEventFilter
from fetchly.telemetry.auth import forbidden, has_admin_token
from fetchly.worker.models import JobEvents


def add_job_routes(
    app: web.Application, events: JobEventRepository, *, admin_token: str
) -> None:
    """The routes answer 403 without `Authorization: Bearer <token>`: the
    events name the chats and the links posted in them.
    """

    async def list_events(request: web.Request) -> web.Response:
        if not has_admin_token(request, admin_token):
            return forbidden()

        try:
            wanted = JobEventFilter.model_validate(dict(request.query))
        except ValidationError as error:
            return web.json_response({"detail": str(error)}, status=400)

        body = JobEvents(events=await events.find(wanted))

        return web.json_response(body.model_dump(mode="json"))

    app.router.add_get("/events", list_events)
