# Third-party imports
import structlog
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.webhook.aiohttp_server import SimpleRequestHandler
from aiohttp import web

# Local imports
from fetchly.gateway.commands import StatsCommand, send_help
from fetchly.gateway.in_flight import InFlightUpdates
from fetchly.gateway.intake import LinkIntake
from fetchly.gateway.membership import MembershipTracker

log = structlog.stdlib.get_logger(__name__)


def build_dispatcher(
    intake: LinkIntake,
    stats: StatsCommand,
    membership: MembershipTracker,
    owner_id: int,
) -> Dispatcher:
    router = Router()
    # Bound __call__ methods
    # aiogram does not recognise callable objects as coroutines
    router.message.register(send_help, Command("start", "help"))
    router.message.register(
        stats.__call__, Command("stats"), F.from_user.id == owner_id
    )
    router.message.register(intake.__call__, F.entities | F.caption_entities)
    router.my_chat_member.register(membership.__call__)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)

    return dispatcher


def build_webhook_app(
    dispatcher: Dispatcher,
    bot: Bot,
    *,
    secret: str,
    path: str,
    shutdown_wait_seconds: float,
) -> web.Application:
    """The app Telegram sends updates to.

    On shutdown the updates already answered to Telegram are handled to the
    end, for at most `shutdown_wait_seconds`.
    """
    app = web.Application()
    in_flight = InFlightUpdates()
    dispatcher.update.outer_middleware(in_flight)

    async def finish_updates(_: web.Application) -> None:
        if not await in_flight.wait(shutdown_wait_seconds):
            log.warning("updates_abandoned", updates=in_flight.count)

    # Before the handler is registered
    # its own shutdown hook closes the session of the bot
    app.on_shutdown.append(finish_updates)

    # Updates are handled in background tasks
    # Telegram gets its answer immediately
    # A slow answer would make it send the update again
    handler = SimpleRequestHandler(
        dispatcher, bot, handle_in_background=True, secret_token=secret
    )
    handler.register(app, path=path)

    return app
