"""add release_date to filmweb_media

The Filmweb premiere date, used to keep not yet released titles out of the
watch proposals.

Revision ID: 20261219_01
Revises: 20261218_01
Create Date: 2026-12-19 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261219_01"
down_revision: str | None = "20261218_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_NAME = "filmweb_media"
COLUMN_NAME = "release_date"


def _table_columns(conn) -> set[str]:
    inspector = sa.inspect(conn)
    if TABLE_NAME not in inspector.get_table_names():
        return set()
    return {column["name"] for column in inspector.get_columns(TABLE_NAME)}


def upgrade() -> None:
    """Add the column unless the table is missing or already has it."""
    columns = _table_columns(op.get_bind())
    if columns and COLUMN_NAME not in columns:
        op.add_column(TABLE_NAME, sa.Column(COLUMN_NAME, sa.Date(), nullable=True))


def downgrade() -> None:
    if COLUMN_NAME in _table_columns(op.get_bind()):
        op.drop_column(TABLE_NAME, COLUMN_NAME)
