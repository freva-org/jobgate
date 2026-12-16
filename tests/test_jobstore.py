"""Jobs in the database, through the real migrations."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from reflow.executors import ElementState, JobStatus

from jobgate.db import create_engine, migrate
from jobgate.identity import Identity
from jobgate.jobstate import apply
from jobgate.jobstore import REASON_LENGTH, JobStore

pytestmark = pytest.mark.anyio

T0 = datetime(2027, 1, 1, 12, tzinfo=UTC)
JANE = Identity(
    user="jane", subject="s-jane", issuer="https://idp", provider="kc", caller="freva"
)
JOE = Identity(
    user="joe", subject="s-joe", issuer="https://idp", provider="kc", caller="freva"
)


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[JobStore]:
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}")
    await migrate(engine)
    yield JobStore(engine)
    await engine.dispose()


async def submit(store: JobStore, who: Identity, n: int) -> str:
    record = await store.add(
        who,
        scheduler="slurm",
        scheduler_job_id=str(100 + n),
        job_name=f"job-{n}",
        now=T0 + timedelta(minutes=n),
    )
    return record.id


async def test_add_and_get(store: JobStore) -> None:
    job_id = await submit(store, JANE, 1)
    record = await store.get(job_id, JANE)
    assert record is not None
    assert (record.scheduler, record.scheduler_job_id) == ("slurm", "101")
    assert record.identity == JANE
    assert record.submitted_at == T0 + timedelta(minutes=1)
    assert record.state.status is JobStatus.QUEUED
    assert len(record.id) == 16


async def test_only_the_owner_sees_a_job(store: JobStore) -> None:
    job_id = await submit(store, JANE, 1)
    assert await store.get(job_id, JOE) is None
    other_caller = Identity(
        user="jane", subject="s-jane", issuer="https://idp", provider="kc", caller="x"
    )
    assert await store.get(job_id, other_caller) is None
    assert await store.get("nonexistent", JANE) is None


async def test_list_is_newest_first_and_per_owner(store: JobStore) -> None:
    ids = [await submit(store, JANE, n) for n in range(3)]
    await submit(store, JOE, 9)
    listed = await store.list(JANE)
    assert [r.id for r in listed] == ids[::-1]
    assert [r.id for r in await store.list(JANE, limit=2)] == ids[:0:-1]


async def test_save_state_round_trips(store: JobStore) -> None:
    job_id = await submit(store, JANE, 1)
    record = await store.get(job_id, JANE)
    assert record is not None
    ended = apply(
        record.state,
        ElementState(JobStatus.ENDED, "OUT_OF_MEMORY"),
        T0 + timedelta(hours=1),
    )
    await store.save_state(job_id, ended)
    again = await store.get(job_id, JANE)
    assert again is not None
    assert again.state == ended


async def test_long_reasons_are_cut(store: JobStore) -> None:
    job_id = await submit(store, JANE, 1)
    record = await store.get(job_id, JANE)
    assert record is not None
    state = apply(record.state, ElementState(JobStatus.QUEUED, "X" * 200), T0)
    await store.save_state(job_id, state)
    again = await store.get(job_id, JANE)
    assert again is not None
    assert again.state.reason == "X" * REASON_LENGTH


async def test_saving_an_unknown_job_fails(store: JobStore) -> None:
    job_id = await submit(store, JANE, 1)
    record = await store.get(job_id, JANE)
    assert record is not None
    with pytest.raises(KeyError):
        await store.save_state("nonexistent", record.state)
