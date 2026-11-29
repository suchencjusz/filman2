"""add seen_in_cinema column to filmweb_user_watched

Revision ID: 20261129_02
Revises: 20261129_01
Create Date: 2026-11-29 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261129_02"
down_revision: str | None = "20261129_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "filmweb_user_watched",
        sa.Column("seen_in_cinema", sa.Boolean(), nullable=False, server_default=sa.text("0")),
    )


def downgrade() -> None:
    op.drop_column("filmweb_user_watched", "seen_in_cinema")
