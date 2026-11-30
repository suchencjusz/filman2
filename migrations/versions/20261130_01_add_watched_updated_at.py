"""add updated_at column to filmweb_user_watched

Tracks when a watched entry was last refreshed so the silent refresh
rotation can pick the least recently refreshed items first (NULLs first,
i.e. entries never refreshed since the column was introduced).

Revision ID: 20261130_01
Revises: 20261129_02
Create Date: 2026-11-30 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261130_01"
down_revision: str | None = "20261129_02"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE_NAME = "filmweb_user_watched"
COLUMN_NAME = "updated_at"
INDEX_NAME = "ix_filmweb_user_watched_updated_at"


def _table_columns(conn) -> set[str]:
    inspector = sa.inspect(conn)
    if TABLE_NAME not in inspector.get_table_names():
        return set()
    return {column["name"] for column in inspector.get_columns(TABLE_NAME)}


def _index_names(conn) -> set[str]:
    inspector = sa.inspect(conn)
    if TABLE_NAME not in inspector.get_table_names():
        return set()
    return {index["name"] for index in inspector.get_indexes(TABLE_NAME)}


def upgrade() -> None:
    """Add updated_at column and index, skipping anything that already exists.

    The guards keep the migration re-runnable for databases that already got
    the column through ``Base.metadata.create_all`` (dev/test databases).
    Existing rows stay NULL on purpose so they are refreshed first.
    """
    conn = op.get_bind()
    existing_columns = _table_columns(conn)
    if not existing_columns:
        return

    if COLUMN_NAME not in existing_columns:
        op.add_column(TABLE_NAME, sa.Column(COLUMN_NAME, sa.DateTime(), nullable=True))

    if INDEX_NAME not in _index_names(conn):
        op.create_index(INDEX_NAME, TABLE_NAME, [COLUMN_NAME], unique=False)


def downgrade() -> None:
    conn = op.get_bind()
    existing_columns = _table_columns(conn)
    if not existing_columns:
        return

    if INDEX_NAME in _index_names(conn):
        op.drop_index(INDEX_NAME, table_name=TABLE_NAME)

    if COLUMN_NAME in existing_columns:
        op.drop_column(TABLE_NAME, COLUMN_NAME)
