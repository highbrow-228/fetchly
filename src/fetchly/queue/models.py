# Standard library imports
import time
import uuid
from typing import Any, Optional

# Third-party imports
from pydantic import BaseModel, Field

# Local imports
from fetchly.domain.enums import Platform


class Job(BaseModel, frozen=True):
    chat_id: int = Field(description="Chat the link was posted in")
    chat_type: str = Field(
        description="Telegram chat type: private, group, supergroup or channel"
    )
    message_id: int = Field(
        description="Message with the link; the bot replies to it"
    )
    platform: Platform = Field(description="Platform the link belongs to")
    url: str = Field(description="Link to download, in canonical form")
    id: str = Field(
        default_factory=lambda: uuid.uuid4().hex,
        description=(
            "Names the link through the queue, the logs and the DB; the same"
            " on every try"
        ),
    )
    queued_at: Optional[float] = Field(
        default_factory=time.time,
        description=(
            "Unix time the gateway queued the link; None = queued before"
            " jobs carried it"
        ),
    )
    attempt: int = Field(
        default=1,
        description=(
            "Which try this is: 1 for a new job, +1 each time a failed job is"
            " queued again"
        ),
    )

    # Any is the key type redis-py's xadd expects
    def to_fields(self) -> dict[Any, Any]:
        return {
            "chat_id": str(self.chat_id),
            "chat_type": self.chat_type,
            "message_id": str(self.message_id),
            "platform": self.platform.value,
            "url": self.url,
            "attempt": str(self.attempt),
            "id": self.id,
            # Absent, not empty, when unknown
            **(
                {"queued_at": str(self.queued_at)}
                if self.queued_at is not None
                else {}
            ),
        }

    @classmethod
    def from_fields(cls, fields: dict[str, str]) -> "Job":
        # Entries queued by a version without ids get one here
        # and keep it from then on, a retry writes it back
        known = {"id": fields["id"]} if "id" in fields else {}
        queued_at = fields.get("queued_at")

        return cls(
            **known,
            queued_at=float(queued_at) if queued_at else None,
            chat_id=int(fields["chat_id"]),
            chat_type=fields["chat_type"],
            message_id=int(fields["message_id"]),
            platform=Platform(fields["platform"]),
            url=fields["url"],
            attempt=int(fields["attempt"]),
        )


class Delivery(BaseModel, frozen=True):
    id: str = Field(description="Id of the queue entry in the Redis stream")
    job: Job = Field(description="The job read from the queue")
    deliveries: int = Field(
        description=(
            "Times Redis gave this entry to a worker; above 1 = a worker died"
            " on it"
        )
    )

    @property
    def attempt(self) -> int:
        """Total attempts so far: explicit retries plus crash redeliveries."""
        return self.job.attempt + self.deliveries - 1
