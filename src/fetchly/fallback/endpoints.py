# Standard library imports
import hmac

# Third-party imports
from aiohttp import web
from pydantic import ValidationError

# Local imports
from fetchly.fallback.config import fallback_settings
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
    app: web.Application,
    login: HelperLoginService,
    helper: HelperChain,
    *,
    admin_token: str,
) -> None:
    """The login routes answer 403 without `Authorization: Bearer <token>`.

    An empty admin_token refuses every caller.
    """

    def allowed(request: web.Request) -> bool:
        given = request.headers.get("Authorization", "")
        if not admin_token or not given.startswith(
            fallback_settings.bearer_prefix
        ):
            return False

        # aiohttp keeps bytes that are not UTF-8 as surrogates
        token = given.removeprefix(fallback_settings.bearer_prefix).encode(
            errors="surrogateescape"
        )

        return hmac.compare_digest(token, admin_token.encode())

    async def state(_: web.Request) -> web.Response:
        body = HelperState(logged_in=await login.logged_in(), bots=helper.bots)

        return web.json_response(body.model_dump(mode="json"))

    async def send_code(request: web.Request) -> web.Response:
        if not allowed(request):
            return _forbidden()

        try:
            start = LoginStart.model_validate_json(await request.read())
            await login.send_code(start.phone)
        except (ValidationError, HelperLoginError) as error:
            return _refused(error)

        return web.Response(status=204)

    async def confirm(request: web.Request) -> web.Response:
        if not allowed(request):
            return _forbidden()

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


def _forbidden() -> web.Response:
    return web.json_response(
        {"detail": "the admin token is missing or wrong"},
        status=403,
    )
