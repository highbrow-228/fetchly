# Standard library imports
from typing import Optional

# Third-party imports
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0003"
down_revision: Optional[str] = "0002"
branch_labels: Optional[str] = None
depends_on: Optional[str] = None


def upgrade() -> None:
    op.create_table(
        "job_events",
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("job_id", sa.String(32), nullable=False),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("chat_id", sa.BigInteger, nullable=False),
        sa.Column("message_id", sa.BigInteger, nullable=False),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("level", sa.String(16), nullable=False),
        sa.Column("event", sa.String(64), nullable=False),
        sa.Column("fields", JSONB, nullable=False),
        postgresql_partition_by="RANGE (created_at)",
    )

    op.create_index(
        "ix_job_events_job", "job_events", ["job_id", "created_at"]
    )
    op.create_index(
        "ix_job_events_event", "job_events", ["event", "created_at"]
    )
    # Monthly partitions are created by the worker
    # this one catches anything else
    op.execute(
        "CREATE TABLE job_events_default PARTITION OF job_events DEFAULT"
    )

    op.add_column(
        "downloads", sa.Column("job_id", sa.String(32), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("downloads", "job_id")
    op.drop_table("job_events")
