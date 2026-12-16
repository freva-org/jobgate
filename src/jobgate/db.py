"""The database: tables, engine and schema migrations (Alembic)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import JSON, DateTime, Index, Integer, String, TypeDecorator
from sqlalchemy.engine import Connection, Dialect
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class UTCDateTime(TypeDecorator[datetime]):
    """A timestamp stored as UTC and always read back time-zone aware.

    SQLite keeps no time zone; this makes every backend behave alike.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> Any:
        """Store *value* as naive UTC."""
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime: use time-zone aware ones")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        """Read *value* back as aware UTC."""
        if value is None:
            return None
        if not isinstance(value, datetime):
            raise TypeError(f"expected a datetime, got {value!r}")
        return value.replace(tzinfo=UTC)


class Base(DeclarativeBase):
    """Base of jobgate's tables."""


class ApiToken(Base):
    """A gateway API token: bound to a user (issuer and subject) and a caller."""

    __tablename__ = "api_tokens"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    secret_hash: Mapped[str] = mapped_column(String(64))
    username: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(String(255))
    issuer: Mapped[str] = mapped_column(String(512))
    provider: Mapped[str] = mapped_column(String(64))
    caller: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    __table_args__ = (Index("ix_api_tokens_owner", "issuer", "subject", "caller"),)


class Job(Base):
    """A job jobgate submitted, and the last state the scheduler reported.

    Owned like a token: by the user (issuer and subject) through a caller.
    The state is a cache: see `jobgate.jobstate` for when it is refreshed.
    """

    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    scheduler: Mapped[str] = mapped_column(String(16))
    scheduler_job_id: Mapped[str] = mapped_column(String(64))
    username: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(String(255))
    issuer: Mapped[str] = mapped_column(String(512))
    provider: Mapped[str] = mapped_column(String(64))
    caller: Mapped[str] = mapped_column(String(64))
    job_name: Mapped[str] = mapped_column(String(200))
    submitted_at: Mapped[datetime] = mapped_column(UTCDateTime())
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime())
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    __table_args__ = (
        Index("ix_jobs_owner", "issuer", "subject", "caller", "submitted_at"),
        Index("ix_jobs_scheduler_job", "scheduler", "scheduler_job_id"),
    )


class AuditEntry(Base):
    """One thing someone did, or was refused: written once, never changed.

    See `jobgate.audit`.
    """

    __tablename__ = "audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime())
    action: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(16))
    caller: Mapped[str | None] = mapped_column(String(64), nullable=True)
    username: Mapped[str | None] = mapped_column(String(32), nullable=True)
    issuer: Mapped[str | None] = mapped_column(String(512), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    token_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    job_id: Mapped[str | None] = mapped_column(String(16), nullable=True)
    scheduler_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSON())

    __table_args__ = (
        Index("ix_audit_at", "at"),
        Index("ix_audit_user", "username", "at"),
    )


def create_engine(url: str) -> AsyncEngine:
    """Return an async engine for *url*."""
    return create_async_engine(url)


def alembic_config(url: str) -> Config:
    """Return the Alembic configuration of jobgate's migrations."""
    config = Config()
    config.set_main_option("script_location", "jobgate:migrations")
    # configparser reads "%" as interpolation: percent-encoded characters
    # in the URL (a password's "%40", say) must be doubled.
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def _upgrade(connection: Connection, url: str) -> None:
    config = alembic_config(url)
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


async def migrate(engine: AsyncEngine) -> None:
    """Bring the schema of *engine*'s database up to date."""
    url = engine.url.render_as_string(hide_password=False)
    async with engine.begin() as connection:
        await connection.run_sync(_upgrade, url)
