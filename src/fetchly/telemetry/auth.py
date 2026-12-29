# Standard library imports
import hmac

# Third-party imports
from aiohttp import web

# Local imports
from fetchly.telemetry.config import telemetry_settings


def has_admin_token(request: web.Request, admin_token: str) -> bool:
    """True if the request carries `Authorization: Bearer <admin_token>`.

    An empty admin_token refuses every caller.
    """
    given = request.headers.get("Authorization", "")
    if not admin_token or not given.startswith(
        telemetry_settings.bearer_prefix
    ):
        return False

    # aiohttp keeps bytes that are not UTF-8 as surrogates
    token = given.removeprefix(telemetry_settings.bearer_prefix).encode(
        errors="surrogateescape"
    )

    return hmac.compare_digest(token, admin_token.encode())


def forbidden() -> web.Response:
    return web.json_response(
        {"detail": "the admin token is missing or wrong"},
        status=403,
    )
