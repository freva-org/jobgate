"""When to ask the scheduler about a job, and what to keep of its answer.

The database caches each job's state. These rules decide, without any I/O,
whether a cached state is still good and how a new answer from the
scheduler (reflow's `ElementState`) changes it:

- A job that ended *with a reason* (``COMPLETED``, ``FAILED``, ...) is
  final: never asked about again. That also keeps its outcome after the
  scheduler's accounting has purged it.
- Any other job is asked about again once its state is older than the
  refresh interval, so however often callers poll, the scheduler hears at
  most one query per job and interval.
- A job can end before accounting knows why (Slurm without its record
  yet). That isn't final: it is asked about again until a reason arrives,
  or until ``reason_wait`` has passed since it was first seen ended.
- ``UNKNOWN`` (scheduler unreachable, sudo refused) never overwrites what
  is known; only ``checked_at`` moves, so a scheduler outage isn't hammered
  either. ``updated_at`` says when the scheduler last confirmed the state.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from reflow.executors import ElementState, JobStatus


@dataclass(frozen=True)
class JobState:
    """A job's cached state."""

    status: JobStatus
    """``QUEUED``, ``RUNNING``, ``ENDED`` or ``UNKNOWN``."""
    reason: str
    """The scheduler's own word, e.g. ``PENDING`` or ``OUT_OF_MEMORY``."""
    updated_at: datetime
    """When the scheduler last confirmed this state."""
    checked_at: datetime
    """When the scheduler was last asked, whatever it answered."""
    ended_at: datetime | None = None
    """When the job was first seen ended."""


@dataclass(frozen=True)
class RefreshPolicy:
    """How long cached states stay good."""

    interval: timedelta
    """Ask the scheduler about an unfinished job at most this often."""
    reason_wait: timedelta
    """Wait this long for the reason of an ended job, then stop asking."""


def submitted(now: datetime) -> JobState:
    """Return the state of a job the scheduler has just accepted."""
    return JobState(JobStatus.QUEUED, "SUBMITTED", updated_at=now, checked_at=now)


def is_final(state: JobState, policy: RefreshPolicy, now: datetime) -> bool:
    """Whether *state* can't change any more."""
    if state.status is not JobStatus.ENDED or state.ended_at is None:
        return False
    return bool(state.reason) or now - state.ended_at >= policy.reason_wait


def needs_refresh(state: JobState, policy: RefreshPolicy, now: datetime) -> bool:
    """Whether to ask the scheduler about the job before answering."""
    if is_final(state, policy, now):
        return False
    return now - state.checked_at >= policy.interval


def apply(state: JobState, observed: ElementState, now: datetime) -> JobState:
    """Return *state* updated with the scheduler's answer *observed*."""
    if observed.status is JobStatus.UNKNOWN:
        return dataclasses.replace(state, checked_at=now)
    ended_at = None
    if observed.status is JobStatus.ENDED:
        ended_at = state.ended_at or now
    return JobState(
        status=observed.status,
        reason=observed.reason,
        updated_at=now,
        checked_at=now,
        ended_at=ended_at,
    )


Outcome = Literal["completed", "failed", "cancelled", "timeout", "out_of_memory"]

#: Reasons that say how a job ended, by scheduler word; any other word of
#: an ended job (``FAILED``, Slurm's ``NODE_FAIL``, Grid Engine's
#: ``KILLED``, ...) means it failed.
_OUTCOMES: dict[str, Outcome] = {
    "COMPLETED": "completed",
    "CANCELLED": "cancelled",
    "CANCELED": "cancelled",  # Flux
    "TIMEOUT": "timeout",
    "DEADLINE": "timeout",  # Slurm: ended at its deadline
    "OUT_OF_MEMORY": "out_of_memory",
}


def outcome(state: JobState) -> Outcome | None:
    """How a job ended, in the same words for every scheduler.

    ``completed``, ``failed``, ``cancelled``, ``timeout`` or
    ``out_of_memory``; ``None`` for a job that hasn't ended, or whose
    scheduler hasn't said how.

    >>> from datetime import datetime, timezone
    >>> now = datetime.now(timezone.utc)
    >>> outcome(JobState(JobStatus.ENDED, "CANCELED", updated_at=now, checked_at=now))
    'cancelled'
    """
    if state.status is not JobStatus.ENDED or not state.reason:
        return None
    return _OUTCOMES.get(state.reason.upper(), "failed")
