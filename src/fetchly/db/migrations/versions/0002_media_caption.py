# Standard library imports
from typing import Optional

# Third-party imports
import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Optional[str] = "0001"
branch_labels: Optional[str] = None
depends_on: Optional[str] = None


def upgrade() -> None:
    op.add_column("media_cache", sa.Column("caption", sa.Text, nullable=True))


def downgrade() -> None:
    op.drop_column("media_cache", "caption")
