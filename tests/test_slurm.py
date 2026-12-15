"""Submitting through reflow to the Slurm of ``dev-env/compose.yaml``.

``just test-slurm`` runs this file as the user ``jobgate`` inside the Slurm
container, where jobgate's multi-user mode will run: it submits for jane and
joe through ``sudo -n -u USER --``, as reflow's executor prefix. Skipped
unless ``JOBGATE_TEST_SLURM`` is set.
"""

from __future__ import annotations

import getpass
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from reflow.executors import ElementState, JobResources, JobStatus
from reflow.executors.slurm import SlurmExecutor
from reflow.executors.util import ExecutorError

SLURM = os.environ.get("JOBGATE_TEST_SLURM", "")

pytestmark = pytest.mark.skipif(not SLURM, reason="set JOBGATE_TEST_SLURM")

#: Long enough for the scheduler's pass (every 5 s) and sacct to catch up.
TIMEOUT = 60.0


@pytest.fixture(autouse=True, scope="module")
def _as_jobgate() -> None:
    """Refuse to run as anyone but the service user: the sudo rule is its."""
    if getpass.getuser() != "jobgate":
        pytest.fail("run as the user jobgate in the Slurm container: just test-slurm")


def executor(user: str) -> SlurmExecutor:
    """Return an executor that submits as *user*, as multi-user mode will."""
    return SlurmExecutor(mode="sbatch").with_prefix(["sudo", "-n", "-u", user, "--"])


def resources(name: str, **options: Any) -> JobResources:
    """Return small resources for a test job, run in /tmp without output.

    The checkout (the working directory) belongs to your host user, so the
    job's user couldn't write its output there.
    """
    return JobResources(
        job_name=name,
        mem="100M",
        time_limit="00:05:00",
        output_path=Path("/dev/null"),
        submit_options={"chdir": "/tmp", **options},
    )


def wait_for(executor: SlurmExecutor, job_id: str, status: JobStatus) -> ElementState:
    """Poll *job_id* until reflow reports *status*; fail on timeout."""
    deadline = time.monotonic() + TIMEOUT
    state = executor.job_states(job_id).overall()
    while state.status is not status:
        ended_early = state.status is JobStatus.ENDED
        if ended_early or time.monotonic() > deadline:
            pytest.fail(f"job {job_id} is {state}, wanted {status.value}")
        time.sleep(0.5)
        state = executor.job_states(job_id).overall()
    return state


def job_field(job_id: str, field: str) -> str:
    """Return *field* of *job_id* from accounting, as jobgate sees it."""
    result = subprocess.run(
        [
            "sacct",
            "-j",
            job_id,
            "--allocations",
            "--noheader",
            "--parsable2",
            f"--format={field}",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_job_runs_as_the_user() -> None:
    """A job submitted for jane runs as jane and completes."""
    jane = executor("jane")
    job_id = jane.submit(resources("as-jane"), ["id", "-un"])
    assert wait_for(jane, job_id, JobStatus.ENDED).reason == "COMPLETED"
    assert job_field(job_id, "User") == "jane"


def test_reflow_defaults_fit() -> None:
    """reflow's default resources (4G, 30 min) are accepted and run."""
    jane = executor("jane")
    defaults = JobResources(job_name="defaults", submit_options={"chdir": "/tmp"})
    job_id = jane.submit(defaults, ["true"])
    assert wait_for(jane, job_id, JobStatus.ENDED).reason == "COMPLETED"


def test_failure_is_reported() -> None:
    """A job that exits non-zero ends FAILED."""
    jane = executor("jane")
    job_id = jane.submit(resources("fails"), ["false"])
    assert wait_for(jane, job_id, JobStatus.ENDED).reason == "FAILED"


def test_scheduler_starts_later_jobs() -> None:
    """A job the scheduler starts on a later pass runs, too.

    Without slurmdbd, the scheduler calls such a job's account invalid and
    it stays pending: only jobs started at submit time ever run.
    """
    jane = executor("jane")
    job_id = jane.submit(resources("later", begin="now+3"), ["true"])
    assert wait_for(jane, job_id, JobStatus.ENDED).reason == "COMPLETED"


def test_cancel() -> None:
    """jane can cancel her running job."""
    jane = executor("jane")
    job_id = jane.submit(resources("cancel-me"), ["sleep", "300"])
    wait_for(jane, job_id, JobStatus.RUNNING)
    jane.cancel(job_id)
    assert wait_for(jane, job_id, JobStatus.ENDED).reason == "CANCELLED"
    jane.cancel(job_id)  # again: the job is gone, that's fine


def test_other_users_cannot_cancel() -> None:
    """joe can't cancel jane's job: Slurm checks who asks, reflow raises."""
    jane, joe = executor("jane"), executor("joe")
    job_id = jane.submit(resources("not-joes"), ["sleep", "300"])
    try:
        wait_for(jane, job_id, JobStatus.RUNNING)
        with pytest.raises(ExecutorError, match="permission denied"):
            joe.cancel(job_id)
        assert jane.job_states(job_id).overall().status is JobStatus.RUNNING
    finally:
        jane.cancel(job_id)


@pytest.mark.parametrize(
    ("user", "command"),
    [
        pytest.param("root", ["/usr/bin/squeue"], id="root"),
        pytest.param("slurm", ["/usr/bin/squeue"], id="outside-hpc"),
        pytest.param("jane", ["/bin/sh", "-c", "true"], id="shell"),
    ],
)
def test_sudo_rule_is_narrow(user: str, command: list[str]) -> None:
    """jobgate may run the scheduler commands as hpc members, nothing else."""
    result = subprocess.run(
        ["sudo", "-n", "-u", user, "--", *command], capture_output=True, check=False
    )
    assert result.returncode != 0
