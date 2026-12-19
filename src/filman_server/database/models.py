from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import (
    Date,
    BIGINT,
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship

from .db import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True, unique=True)
    discord_id = Column(BIGINT, index=True, unique=True)

    discord_destinations = relationship("DiscordDestinations", back_populates="user", cascade="all, delete-orphan")

    filmweb_user_mapping = relationship(
        "FilmWebUserMapping",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )


class FilmWebUserMapping(Base):
    __tablename__ = "filmweb_user_mapping"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, unique=True)
    filmweb_id = Column(String(128), index=True, unique=True)

    user = relationship("User", back_populates="filmweb_user_mapping")
    watched = relationship(
        "FilmWebUserWatched",
        back_populates="filmweb_user_mapping",
        cascade="all, delete-orphan",
    )
    watchlist = relationship(
        "FilmWebUserWatchlist",
        back_populates="filmweb_user_mapping",
        cascade="all, delete-orphan",
    )


#
# DISCORD
#


class DiscordGuilds(Base):
    __tablename__ = "discord_guilds"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    discord_guild_id = Column(BIGINT, index=True, unique=True)
    discord_channel_id = Column(BIGINT, index=True, unique=True)


class DiscordDestinations(Base):
    __tablename__ = "discord_destinations"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    discord_guild_id = Column(BIGINT, ForeignKey("discord_guilds.discord_guild_id"), primary_key=True)
    user = relationship("User", back_populates="discord_destinations")


#
# FILMWEB
#


class FilmWebMedia(Base):
    __tablename__ = "filmweb_media"

    id = Column(Integer, primary_key=True, index=True, autoincrement=False)
    media_type = Column(String(16), nullable=False, index=True)
    sub_type = Column(String(32), nullable=True)
    title = Column(String(255), nullable=True)
    original_title = Column(String(255), nullable=True)
    international_title = Column(String(255), nullable=True)
    year = Column(SmallInteger, nullable=True)
    end_year = Column(SmallInteger, nullable=True)
    release_date = Column(Date, nullable=True)
    duration = Column(Integer, nullable=True)
    episodes_count = Column(Integer, nullable=True)
    seasons_count = Column(Integer, nullable=True)
    poster_url = Column(String(255), nullable=True)
    cover_url = Column(String(255), nullable=True)
    synopsis = Column(Text, nullable=True)
    site_recommends = Column(Boolean, nullable=False, default=False, server_default=sa.text("0"))
    community_rate = Column(Float, nullable=True)
    community_votes = Column(Integer, nullable=True)
    want_to_see_count = Column(Integer, nullable=True)
    votes_distribution = Column(JSON, nullable=True)
    critics_rate = Column(Float, nullable=True)
    critics_votes = Column(Integer, nullable=True)
    metadata_updated_at = Column(DateTime, nullable=True)

    tags = relationship("FilmWebTag", secondary="filmweb_media_tags", back_populates="media")
    watched_by = relationship("FilmWebUserWatched", back_populates="media", cascade="all, delete-orphan")
    watchlisted_by = relationship("FilmWebUserWatchlist", back_populates="media", cascade="all, delete-orphan")


class FilmWebTag(Base):
    __tablename__ = "filmweb_tags"

    id = Column(Integer, primary_key=True, autoincrement=True)
    type = Column(String(24), nullable=False)
    external_id = Column(Integer, nullable=True)
    name = Column(String(128), nullable=False)

    __table_args__ = (
        UniqueConstraint("type", "external_id", name="uq_filmweb_tags_type_external_id"),
        Index("ix_filmweb_tags_type_name", "type", "name"),
    )

    media = relationship("FilmWebMedia", secondary="filmweb_media_tags", back_populates="tags")


class FilmWebMediaTag(Base):
    __tablename__ = "filmweb_media_tags"

    media_id = Column(Integer, ForeignKey("filmweb_media.id", ondelete="CASCADE"), primary_key=True)
    tag_id = Column(Integer, ForeignKey("filmweb_tags.id", ondelete="CASCADE"), primary_key=True)


class FilmWebUserWatched(Base):
    __tablename__ = "filmweb_user_watched"

    id_media = Column(Integer, ForeignKey("filmweb_media.id", ondelete="CASCADE"), primary_key=True, index=True)
    filmweb_id = Column(
        String(128),
        ForeignKey("filmweb_user_mapping.filmweb_id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    date = Column(DateTime, nullable=True)
    rate = Column(SmallInteger, nullable=True)
    comment = Column(String(1024), nullable=True)
    favorite = Column(Boolean, nullable=True)
    seen_in_cinema = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    updated_at = Column(DateTime, nullable=True, default=datetime.now, onupdate=datetime.now, index=True)

    media = relationship("FilmWebMedia", back_populates="watched_by")
    filmweb_user_mapping = relationship("FilmWebUserMapping", back_populates="watched")


class FilmWebUserWatchlist(Base):
    __tablename__ = "filmweb_user_watchlist"

    id_media = Column(Integer, ForeignKey("filmweb_media.id", ondelete="CASCADE"), primary_key=True, index=True)
    filmweb_id = Column(
        String(128),
        ForeignKey("filmweb_user_mapping.filmweb_id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    priority = Column(SmallInteger, nullable=True)
    date = Column(DateTime, nullable=True)

    media = relationship("FilmWebMedia", back_populates="watchlisted_by")
    filmweb_user_mapping = relationship("FilmWebUserMapping", back_populates="watchlist")


#
# TASKS
#


class Task(Base):
    __tablename__ = "tasks"

    task_id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    task_status = Column(String(32))
    task_type = Column(String(64))
    task_job = Column(String(256))
    task_created = Column(DateTime)
    task_started = Column(DateTime)
    task_finished = Column(DateTime)


class AppSetting(Base):
    """Small key/value store for runtime configuration (e.g. the Filmweb session cookie)."""

    __tablename__ = "app_settings"

    key = Column(String(64), primary_key=True)
    value = Column(Text, nullable=True)
    updated_at = Column(DateTime, nullable=True, default=datetime.now, onupdate=datetime.now)
