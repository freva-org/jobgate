"""When cached job states are refreshed, and what an answer changes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from reflow.executors import ElementState, JobStatus

from jobgate.jobstate import (
    JobState,
    RefreshPolicy,
    apply,
    is_final,
    needs_refresh,
    outcome,
    submitted,
)

T0 = datetime(2027, 1, 1, 12, tzinfo=UTC)
POLICY = RefreshPolicy(
    interval=timedelta(seconds=10), reason_wait=timedelta(minutes=10)
)


def later(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


def test_a_new_job_is_queued_and_fresh() -> None:
    state = submitted(T0)
    assert (state.status, state.reason) == (JobStatus.QUEUED, "SUBMITTED")
    assert not needs_refresh(state, POLICY, later(9))
    assert needs_refresh(state, POLICY, later(10))


def test_running_updates_everything() -> None:
    state = apply(submitted(T0), ElementState(JobStatus.RUNNING, "RUNNING"), later(12))
    assert state == JobState(
        JobStatus.RUNNING, "RUNNING", updated_at=later(12), checked_at=later(12)
    )


def test_ended_with_reason_is_final() -> None:
    state = apply(submitted(T0), ElementState(JobStatus.ENDED, "FAILED"), later(30))
    assert state.ended_at == later(30)
    assert is_final(state, POLICY, later(30))
    assert not needs_refresh(state, POLICY, later(10**6))


def test_ended_without_reason_waits_for_one() -> None:
    state = apply(submitted(T0), ElementState(JobStatus.ENDED), later(30))
    assert not is_final(state, POLICY, later(30))
    assert needs_refresh(state, POLICY, later(40))
    # The reason arrives; the job was first seen ended at 30 s.
    state = apply(state, ElementState(JobStatus.ENDED, "COMPLETED"), later(45))
    assert (state.reason, state.ended_at) == ("COMPLETED", later(30))
    assert is_final(state, POLICY, later(45))


def test_ended_without_reason_gives_up_after_reason_wait() -> None:
    state = apply(submitted(T0), ElementState(JobStatus.ENDED), later(30))
    assert needs_refresh(state, POLICY, later(30 + 599))  # still waiting
    assert not is_final(state, POLICY, later(30 + 599))
    assert is_final(state, POLICY, later(30 + 600))  # 10 minutes: give up
    assert not needs_refresh(state, POLICY, later(30 + 600))


def test_unknown_keeps_the_state_but_waits_an_interval() -> None:
    running = apply(
        submitted(T0), ElementState(JobStatus.RUNNING, "RUNNING"), later(12)
    )
    state = apply(running, ElementState(JobStatus.UNKNOWN), later(25))
    assert (state.status, state.reason) == (JobStatus.RUNNING, "RUNNING")
    assert state.updated_at == later(12)  # last confirmed
    assert state.checked_at == later(25)  # last asked
    assert not needs_refresh(state, POLICY, later(34))


def test_requeued_job_is_no_longer_ended() -> None:
    ended = apply(submitted(T0), ElementState(JobStatus.ENDED), later(30))
    state = apply(ended, ElementState(JobStatus.QUEUED, "REQUEUED"), later(41))
    assert state.ended_at is None
    assert not is_final(state, POLICY, later(10**6))


@pytest.mark.parametrize("status", [JobStatus.QUEUED, JobStatus.RUNNING])
def test_active_jobs_are_never_final(status: JobStatus) -> None:
    state = apply(submitted(T0), ElementState(status, status.value), later(1))
    assert not is_final(state, POLICY, later(10**6))


@pytest.mark.parametrize(
    ("status", "reason", "expected"),
    [
        (JobStatus.ENDED, "COMPLETED", "completed"),
        (JobStatus.ENDED, "CANCELLED", "cancelled"),
        (JobStatus.ENDED, "CANCELED", "cancelled"),  # Flux
        (JobStatus.ENDED, "TIMEOUT", "timeout"),
        (JobStatus.ENDED, "DEADLINE", "timeout"),
        (JobStatus.ENDED, "OUT_OF_MEMORY", "out_of_memory"),
        (JobStatus.ENDED, "FAILED", "failed"),
        (JobStatus.ENDED, "NODE_FAIL", "failed"),  # Slurm
        (JobStatus.ENDED, "KILLED", "failed"),  # Grid Engine
        (JobStatus.ENDED, "", None),  # not said yet
        (JobStatus.RUNNING, "RUNNING", None),
        (JobStatus.QUEUED, "COMPLETED", None),  # requeued: not ended
    ],
)
def test_outcome_in_the_same_words_everywhere(
    status: JobStatus, reason: str, expected: str | None
) -> None:
    state = JobState(status, reason, updated_at=T0, checked_at=T0)
    assert outcome(state) == expected
