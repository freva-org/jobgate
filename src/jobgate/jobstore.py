"""Jobs in the database: who submitted what, and its cached state."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime

from reflow.executors import JobStatus
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from .db import Job
from .identity import Identity
from .jobstate import JobState, submitted

#: The reason column's length; longer reasons are cut.
REASON_LENGTH = 64


def new_job_id() -> str:
    """Return a new random job id (16 hex digits)."""
    return secrets.token_hex(8)


@dataclass(frozen=True)
class JobRecord:
    """A stored job."""

    id: str
    """jobgate's id of the job."""
    scheduler: str
    """The scheduler it was submitted to, e.g. ``slurm``."""
    scheduler_job_id: str
    """The scheduler's id of the job."""
    identity: Identity
    """Who submitted it, through which caller."""
    job_name: str
    submitted_at: datetime
    state: JobState


def _record(row: Job) -> JobRecord:
    return JobRecord(
        id=row.id,
        scheduler=row.scheduler,
        scheduler_job_id=row.scheduler_job_id,
        identity=Identity(
            user=row.username,
            subject=row.subject,
            issuer=row.issuer,
            provider=row.provider,
            caller=row.caller,
        ),
        job_name=row.job_name,
        submitted_at=row.submitted_at,
        state=JobState(
            status=JobStatus(row.status),
            reason=row.reason,
            updated_at=row.updated_at,
            checked_at=row.checked_at,
            ended_at=row.ended_at,
        ),
    )


def _owned_by(identity: Identity) -> ColumnElement[bool]:
    return (
        (Job.issuer == identity.issuer)
        & (Job.subject == identity.subject)
        & (Job.caller == identity.caller)
    )


def _owns(row: Job, identity: Identity) -> bool:
    return (row.issuer, row.subject, row.caller) == (
        identity.issuer,
        identity.subject,
        identity.caller,
    )


class JobStore:
    """Jobs, in the database of *engine*."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._session = async_sessionmaker(engine, expire_on_commit=False)

    async def add(
        self,
        identity: Identity,
        *,
        scheduler: str,
        scheduler_job_id: str,
        job_name: str,
        now: datetime,
        job_id: str | None = None,
    ) -> JobRecord:
        """Store a job the scheduler has just accepted for *identity*."""
        state = submitted(now)
        row = Job(
            id=job_id or new_job_id(),
            scheduler=scheduler,
            scheduler_job_id=scheduler_job_id,
            username=identity.user,
            subject=identity.subject,
            issuer=identity.issuer,
            provider=identity.provider,
            caller=identity.caller,
            job_name=job_name,
            submitted_at=now,
            status=state.status.value,
            reason=state.reason[:REASON_LENGTH],
            updated_at=state.updated_at,
            checked_at=state.checked_at,
            ended_at=state.ended_at,
        )
        async with self._session.begin() as session:
            session.add(row)
        return _record(row)

    async def get(self, job_id: str, identity: Identity) -> JobRecord | None:
        """Return job *job_id* if it belongs to *identity*, else ``None``."""
        async with self._session() as session:
            row = await session.get(Job, job_id)
        if row is None or not _owns(row, identity):
            return None
        return _record(row)

    async def list(self, identity: Identity, *, limit: int = 100) -> list[JobRecord]:
        """Return the jobs of *identity*, newest first."""
        query = (
            select(Job)
            .where(_owned_by(identity))
            .order_by(Job.submitted_at.desc())
            .limit(limit)
        )
        async with self._session() as session:
            return [_record(row) for row in (await session.scalars(query))]

    async def save_state(self, job_id: str, state: JobState) -> None:
        """Store *state* as job *job_id*'s state."""
        async with self._session.begin() as session:
            row = await session.get(Job, job_id)
            if row is None:
                raise KeyError(job_id)
            row.status = state.status.value
            row.reason = state.reason[:REASON_LENGTH]
            row.updated_at = state.updated_at
            row.checked_at = state.checked_at
            row.ended_at = state.ended_at
