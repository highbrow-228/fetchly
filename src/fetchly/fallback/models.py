# Standard library imports
from typing import Optional

# Third-party imports
from pydantic import BaseModel, Field


class LoginStart(BaseModel, frozen=True):
    phone: str = Field(
        min_length=1,
        description="Phone number of the account, with the country code",
    )


class LoginCode(BaseModel, frozen=True):
    code: str = Field(
        min_length=1,
        description="Login code Telegram sent to the account",
    )
    password: Optional[str] = Field(
        default=None,
        description="Two-step verification password; None = not set",
    )


class LoginResult(BaseModel, frozen=True):
    account: str = Field(
        description="Username or first name of the account that logged in"
    )


class HelperState(BaseModel, frozen=True):
    logged_in: bool = Field(
        description="True if a session of the helper account is stored"
    )
    bots: list[str] = Field(
        description="Usernames of the helper bots, in the order they are asked"
    )
