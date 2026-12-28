# Third-party imports
from aiohttp import web
from pydantic import ValidationError

# Local imports
from fetchly.fallback.errors import HelperLoginError
from fetchly.fallback.helper import HelperChain
from fetchly.fallback.login_service import HelperLoginService
from fetchly.fallback.models import (
    HelperState,
    LoginCode,
    LoginResult,
    LoginStart,
)


def add_helper_routes(
    app: web.Application, login: HelperLoginService, helper: HelperChain
) -> None:
    async def state(_: web.Request) -> web.Response:
        body = HelperState(logged_in=await login.logged_in(), bots=helper.bots)

        return web.json_response(body.model_dump(mode="json"))

    async def send_code(request: web.Request) -> web.Response:
        try:
            start = LoginStart.model_validate_json(await request.read())
            await login.send_code(start.phone)
        except (ValidationError, HelperLoginError) as error:
            return _refused(error)

        return web.Response(status=204)

    async def confirm(request: web.Request) -> web.Response:
        try:
            answer = LoginCode.model_validate_json(await request.read())
            account = await login.confirm(answer.code, answer.password)
        except (ValidationError, HelperLoginError) as error:
            return _refused(error)

        body = LoginResult(account=account)

        return web.json_response(body.model_dump(mode="json"))

    app.router.add_get("/helper", state)
    app.router.add_post("/helper/login", send_code)
    app.router.add_post("/helper/login/code", confirm)


def _refused(error: Exception) -> web.Response:
    return web.json_response({"detail": str(error)}, status=400)
