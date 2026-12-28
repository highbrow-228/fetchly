class LockTimeoutError(Exception):
    """Another worker held the link lock for too long."""


class SendError(Exception):
    """Telegram accepted the request but returned no usable media."""
