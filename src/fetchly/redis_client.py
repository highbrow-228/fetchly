# Third-party imports
from redis.asyncio import Redis

# Local imports
from fetchly.config import Settings


def create_redis(settings: Settings) -> Redis:
    return Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        password=settings.redis_password.get_secret_value(),
        socket_timeout=settings.queue_block_seconds
        + settings.redis_socket_timeout_margin_seconds,
        decode_responses=True,
    )
