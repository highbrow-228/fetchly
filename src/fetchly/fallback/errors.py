# Local imports
from fetchly.fallback.config import fallback_settings


class HelperError(Exception):
    """The helper bot gave no usable media."""


class HelperRefusedError(HelperError):
    """The helper bot said it cannot get the media; `text` is its reason, for
    the user.
    """

    def __init__(self, text: str) -> None:
        super().__init__(
            "refused"
            # The text stays out of the logs, it may contain the link
        )
        self.text = text[: fallback_settings.refusal_max_length]


class HelperLoggedOutError(HelperError):
    """No account is logged in, so the helper bots cannot be asked."""


class HelperLoginError(Exception):
    """The login of the helper account cannot go on; the text says why."""
