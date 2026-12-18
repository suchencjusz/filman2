"""add app_settings key/value table

Holds runtime configuration that can be changed without a redeploy, starting
with the Filmweb session ("remember me") cookie pasted on Discord.

Revision ID: 20261218_01
Revises: 20261130_01
Create Date: 2026-12-18 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261218_01"
down_revision: str | None = "20261130_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_NAME = "app_settings"


def _table_exists(conn) -> bool:
    return TABLE_NAME in sa.inspect(conn).get_table_names()


def upgrade() -> None:
    """Create the table unless ``Base.metadata.create_all`` already did."""
    conn = op.get_bind()
    if _table_exists(conn):
        return

    op.create_table(
        TABLE_NAME,
        sa.Column("key", sa.String(length=64), primary_key=True),
        sa.Column("value", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    conn = op.get_bind()
    if _table_exists(conn):
        op.drop_table(TABLE_NAME)
