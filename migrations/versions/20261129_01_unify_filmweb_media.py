"""unify filmweb_media, add typed filmweb_tags and data migration

Revision ID: 20261129_01
Revises: 20250905_01
Create Date: 2026-11-29 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261129_01"
down_revision: str | None = "20250905_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "filmweb_media",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("media_type", sa.String(length=16), nullable=False),
        sa.Column("sub_type", sa.String(length=32), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=True),
        sa.Column("original_title", sa.String(length=255), nullable=True),
        sa.Column("international_title", sa.String(length=255), nullable=True),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("end_year", sa.SmallInteger(), nullable=True),
        sa.Column("duration", sa.Integer(), nullable=True),
        sa.Column("episodes_count", sa.Integer(), nullable=True),
        sa.Column("seasons_count", sa.Integer(), nullable=True),
        sa.Column("poster_url", sa.String(length=255), nullable=True),
        sa.Column("cover_url", sa.String(length=255), nullable=True),
        sa.Column("synopsis", sa.Text(), nullable=True),
        sa.Column("site_recommends", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("community_rate", sa.Float(), nullable=True),
        sa.Column("community_votes", sa.Integer(), nullable=True),
        sa.Column("want_to_see_count", sa.Integer(), nullable=True),
        sa.Column("votes_distribution", sa.JSON(), nullable=True),
        sa.Column("critics_rate", sa.Float(), nullable=True),
        sa.Column("critics_votes", sa.Integer(), nullable=True),
        sa.Column("metadata_updated_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_filmweb_media_id", "filmweb_media", ["id"], unique=False)
    op.create_index("ix_filmweb_media_media_type", "filmweb_media", ["media_type"], unique=False)

    op.create_table(
        "filmweb_tags",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("type", sa.String(length=24), nullable=False),
        sa.Column("external_id", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("type", "external_id", name="uq_filmweb_tags_type_external_id"),
    )
    op.create_index("ix_filmweb_tags_type_name", "filmweb_tags", ["type", "name"], unique=False)

    op.create_table(
        "filmweb_media_tags",
        sa.Column("media_id", sa.Integer(), nullable=False),
        sa.Column("tag_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["media_id"], ["filmweb_media.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tag_id"], ["filmweb_tags.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("media_id", "tag_id"),
    )

    op.create_table(
        "filmweb_user_watched",
        sa.Column("id_media", sa.Integer(), nullable=False),
        sa.Column("filmweb_id", sa.String(length=128), nullable=False),
        sa.Column("date", sa.DateTime(), nullable=True),
        sa.Column("rate", sa.SmallInteger(), nullable=True),
        sa.Column("comment", sa.String(length=1024), nullable=True),
        sa.Column("favorite", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["filmweb_id"], ["filmweb_user_mapping.filmweb_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["id_media"], ["filmweb_media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id_media", "filmweb_id"),
    )
    op.create_index("ix_filmweb_user_watched_filmweb_id", "filmweb_user_watched", ["filmweb_id"], unique=False)
    op.create_index("ix_filmweb_user_watched_id_media", "filmweb_user_watched", ["id_media"], unique=False)

    op.create_table(
        "filmweb_user_watchlist",
        sa.Column("id_media", sa.Integer(), nullable=False),
        sa.Column("filmweb_id", sa.String(length=128), nullable=False),
        sa.Column("priority", sa.SmallInteger(), nullable=True),
        sa.Column("date", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["filmweb_id"], ["filmweb_user_mapping.filmweb_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["id_media"], ["filmweb_media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id_media", "filmweb_id"),
    )
    op.create_index("ix_filmweb_user_watchlist_filmweb_id", "filmweb_user_watchlist", ["filmweb_id"], unique=False)
    op.create_index("ix_filmweb_user_watchlist_id_media", "filmweb_user_watchlist", ["id_media"], unique=False)

    op.execute(
        """
        INSERT INTO filmweb_media (
            id, media_type, title, year, poster_url, community_rate, critics_rate, site_recommends, metadata_updated_at
        )
        SELECT
            id, 'film', title, year, poster_url, community_rate, critics_rate, 0, NULL
        FROM filmweb_movies
        """
    )

    op.execute(
        """
        INSERT INTO filmweb_media (
            id, media_type, title, year, end_year, poster_url, community_rate, critics_rate, site_recommends, metadata_updated_at
        )
        SELECT
            id, 'serial', title, year, other_year, poster_url, community_rate, critics_rate, 0, NULL
        FROM filmweb_series s
        WHERE NOT EXISTS (SELECT 1 FROM filmweb_media m WHERE m.id = s.id)
        """
    )

    op.execute(
        """
        INSERT INTO filmweb_user_watched (id_media, filmweb_id, date, rate, comment, favorite)
        SELECT id_media, filmweb_id, date, rate, comment, favorite
        FROM filmweb_user_watched_movies
        """
    )

    op.execute(
        """
        INSERT INTO filmweb_user_watched (id_media, filmweb_id, date, rate, comment, favorite)
        SELECT id_media, filmweb_id, date, rate, comment, favorite
        FROM filmweb_user_watched_series s
        WHERE NOT EXISTS (
            SELECT 1 FROM filmweb_user_watched w
            WHERE w.id_media = s.id_media AND w.filmweb_id = s.filmweb_id
        )
        """
    )

    op.drop_table("filmweb_user_watched_movies")
    op.drop_table("filmweb_user_watched_series")
    op.drop_table("filmweb_movies")
    op.drop_table("filmweb_series")


def downgrade() -> None:
    op.create_table(
        "filmweb_movies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=True),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("poster_url", sa.String(length=128), nullable=True),
        sa.Column("community_rate", sa.Float(), nullable=True),
        sa.Column("critics_rate", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_filmweb_movies_id", "filmweb_movies", ["id"], unique=False)

    op.create_table(
        "filmweb_series",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=128), nullable=True),
        sa.Column("year", sa.SmallInteger(), nullable=True),
        sa.Column("other_year", sa.SmallInteger(), nullable=True),
        sa.Column("poster_url", sa.String(length=128), nullable=True),
        sa.Column("community_rate", sa.Float(), nullable=True),
        sa.Column("critics_rate", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_filmweb_series_id", "filmweb_series", ["id"], unique=False)

    op.create_table(
        "filmweb_user_watched_movies",
        sa.Column("id_media", sa.Integer(), nullable=False),
        sa.Column("filmweb_id", sa.String(length=128), nullable=False),
        sa.Column("date", sa.DateTime(), nullable=True),
        sa.Column("rate", sa.SmallInteger(), nullable=True),
        sa.Column("comment", sa.String(length=1024), nullable=True),
        sa.Column("favorite", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["filmweb_id"], ["filmweb_user_mapping.filmweb_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["id_media"], ["filmweb_movies.id"]),
        sa.PrimaryKeyConstraint("id_media", "filmweb_id"),
    )
    op.create_index(
        "ix_filmweb_user_watched_movies_filmweb_id", "filmweb_user_watched_movies", ["filmweb_id"], unique=False
    )
    op.create_index("ix_filmweb_user_watched_movies_id_media", "filmweb_user_watched_movies", ["id_media"], unique=False)

    op.create_table(
        "filmweb_user_watched_series",
        sa.Column("id_media", sa.Integer(), nullable=False),
        sa.Column("filmweb_id", sa.String(length=128), nullable=False),
        sa.Column("date", sa.DateTime(), nullable=True),
        sa.Column("rate", sa.SmallInteger(), nullable=True),
        sa.Column("comment", sa.String(length=1024), nullable=True),
        sa.Column("favorite", sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(["filmweb_id"], ["filmweb_user_mapping.filmweb_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["id_media"], ["filmweb_series.id"]),
        sa.PrimaryKeyConstraint("id_media", "filmweb_id"),
    )
    op.create_index(
        "ix_filmweb_user_watched_series_filmweb_id", "filmweb_user_watched_series", ["filmweb_id"], unique=False
    )
    op.create_index("ix_filmweb_user_watched_series_id_media", "filmweb_user_watched_series", ["id_media"], unique=False)

    op.execute(
        """
        INSERT INTO filmweb_movies (id, title, year, poster_url, community_rate, critics_rate)
        SELECT id, title, year, poster_url, community_rate, critics_rate
        FROM filmweb_media
        WHERE media_type = 'film'
        """
    )

    op.execute(
        """
        INSERT INTO filmweb_series (id, title, year, other_year, poster_url, community_rate, critics_rate)
        SELECT id, title, year, end_year, poster_url, community_rate, critics_rate
        FROM filmweb_media
        WHERE media_type = 'serial'
        """
    )

    op.execute(
        """
        INSERT INTO filmweb_user_watched_movies (id_media, filmweb_id, date, rate, comment, favorite)
        SELECT w.id_media, w.filmweb_id, w.date, w.rate, w.comment, w.favorite
        FROM filmweb_user_watched w
        INNER JOIN filmweb_media m ON m.id = w.id_media
        WHERE m.media_type = 'film'
        """
    )

    op.execute(
        """
        INSERT INTO filmweb_user_watched_series (id_media, filmweb_id, date, rate, comment, favorite)
        SELECT w.id_media, w.filmweb_id, w.date, w.rate, w.comment, w.favorite
        FROM filmweb_user_watched w
        INNER JOIN filmweb_media m ON m.id = w.id_media
        WHERE m.media_type = 'serial'
        """
    )

    op.drop_table("filmweb_user_watchlist")
    op.drop_table("filmweb_user_watched")
    op.drop_table("filmweb_media_tags")
    op.drop_table("filmweb_tags")
    op.drop_table("filmweb_media")
