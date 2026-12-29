class WebhookNotRegisteredError(Exception):
    """The gateway has not told Telegram where to send the updates yet."""
