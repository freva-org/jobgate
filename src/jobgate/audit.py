"""The audit log: who did what through which caller, and what was refused.

Every change (a gateway token made or revoked, a job submitted or
cancelled) and every refusal of one is written to the ``audit`` table,
and as a log line. Nothing in the API changes or deletes an entry; only
`AuditLog.purge`, after ``audit_retention_days``, removes old ones.
Reading the log is for admins: ``jobgate audit``.

`entry_line` is pure; `AuditLog` does the I/O.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from .db import AuditEntry
from .identity import Identity

logger = logging.getLogger(__name__)

Outcome = Literal["ok", "refused", "failed"]

#: What is audited.
ACTIONS = ("token.create", "token.revoke", "job.submit", "job.cancel")


@dataclass(frozen=True)
class AuditEvent:
    """One entry of the audit log."""

    action: str
    """One of `ACTIONS`."""
    outcome: Outcome
    """``ok``; ``refused`` (the request or the user was not allowed);
    ``failed`` (the scheduler refused or couldn't be reached)."""
    at: datetime
    caller: str | None = None
    user: str | None = None
    issuer: str | None = None
    subject: str | None = None
    token_id: str | None = None
    job_id: str | None = None
    scheduler_job_id: str | None = None
    client: str | None = None
    """The address the request came from."""
    detail: Mapping[str, Any] = field(default_factory=dict)
    """What else there is to know: the program and its arguments, the
    status and reason of a refusal. Never a secret: not the values of the
    job's environment, only the variables' names."""


def event_for(
    action: str,
    outcome: Outcome,
    at: datetime,
    *,
    identity: Identity | None = None,
    caller: str | None = None,
    **fields: Any,
) -> AuditEvent:
    """Return an event of *identity* (or only *caller*, before the user is known)."""
    if identity is not None:
        return AuditEvent(
            action,
            outcome,
            at,
            caller=identity.caller,
            user=identity.user,
            issuer=identity.issuer,
            subject=identity.subject,
            **fields,
        )
    return AuditEvent(action, outcome, at, caller=caller, **fields)


def entry_line(event: AuditEvent) -> str:
    """Return *event* as one line of JSON, for logs and ``jobgate audit``."""
    values = {
        "at": event.at.isoformat(),
        "action": event.action,
        "outcome": event.outcome,
        "caller": event.caller,
        "user": event.user,
        "issuer": event.issuer,
        "subject": event.subject,
        "token_id": event.token_id,
        "job_id": event.job_id,
        "scheduler_job_id": event.scheduler_job_id,
        "client": event.client,
        "detail": dict(event.detail),
    }
    return json.dumps(
        {k: v for k, v in values.items() if v not in (None, {})}, sort_keys=False
    )


def _event(row: AuditEntry) -> AuditEvent:
    return AuditEvent(
        action=row.action,
        outcome=row.outcome,  # type: ignore[arg-type]
        at=row.at,
        caller=row.caller,
        user=row.username,
        issuer=row.issuer,
        subject=row.subject,
        token_id=row.token_id,
        job_id=row.job_id,
        scheduler_job_id=row.scheduler_job_id,
        client=row.client,
        detail=row.detail,
    )


class AuditLog:
    """The ``audit`` table."""

    PURGE_EVERY = timedelta(days=1)

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        retention_days: int | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.retention_days = retention_days
        self.clock = clock
        self._purged_at: datetime | None = None

    async def record(self, event: AuditEvent) -> None:
        """Write *event*, and log it; purge old entries at most once a day."""
        logger.info("audit %s", entry_line(event))
        async with self._sessions.begin() as session:
            session.add(
                AuditEntry(
                    at=event.at,
                    action=event.action,
                    outcome=event.outcome,
                    caller=event.caller,
                    username=event.user,
                    issuer=event.issuer,
                    subject=event.subject,
                    token_id=event.token_id,
                    job_id=event.job_id,
                    scheduler_job_id=event.scheduler_job_id,
                    client=event.client,
                    detail=dict(event.detail),
                )
            )
        if self.retention_days is not None and (
            self._purged_at is None or event.at - self._purged_at >= self.PURGE_EVERY
        ):
            await self.purge(event.at)

    async def purge(self, now: datetime) -> int:
        """Delete entries older than the retention; return how many."""
        self._purged_at = now
        if self.retention_days is None:
            return 0
        cutoff = now - timedelta(days=self.retention_days)
        async with self._sessions.begin() as session:
            result = await session.execute(
                delete(AuditEntry).where(AuditEntry.at < cutoff)
            )
        removed: int = getattr(result, "rowcount", 0) or 0
        if removed:
            logger.info("audit: deleted %d entries older than %s", removed, cutoff)
        return removed

    async def entries(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        user: str | None = None,
        action: str | None = None,
        caller: str | None = None,
        outcome: str | None = None,
        limit: int = 1000,
    ) -> list[AuditEvent]:
        """Return entries, oldest first, the newest *limit* of those that match."""
        query = select(AuditEntry)
        if since is not None:
            query = query.where(AuditEntry.at >= since)
        if until is not None:
            query = query.where(AuditEntry.at < until)
        if user is not None:
            query = query.where(AuditEntry.username == user)
        if action is not None:
            query = query.where(AuditEntry.action == action)
        if caller is not None:
            query = query.where(AuditEntry.caller == caller)
        if outcome is not None:
            query = query.where(AuditEntry.outcome == outcome)
        query = query.order_by(AuditEntry.id.desc()).limit(limit)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return [_event(row) for row in reversed(rows)]
