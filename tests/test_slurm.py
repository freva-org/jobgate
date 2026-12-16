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
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import KC, AppFactory, Harness, running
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
        workdir=Path("/tmp"),
        submit_options=options,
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


# --- the jobs API, end to end --------------------------------------------------
#
# The app runs in-process with the test harness's identity provider (no
# Keycloak needed), and the container's real Slurm, sudo and users: the
# path a request takes from the API to a job running as jane.

MULTI_USER = {"mode": "multi-user", "multi_user": {"allowed_groups": ["hpc"]}}


@pytest.fixture
def api(make_app: AppFactory) -> Harness:
    """jobgate in multi-user mode, on this container's Slurm."""
    return make_app(
        real_scheduler=True, **MULTI_USER, **running("id", "false", "sleep", "sh")
    )


def api_token(api: Harness, user: str = "jane") -> str:
    """Return a gateway token of *user*."""
    response = api.client.post(
        "/api/v1/tokens",
        headers=api.headers(KC.token(sub=f"sub-{user}", preferred_username=user)),
        json={},
    )
    assert response.status_code == 201, response.text
    token: str = response.json()["token"]
    return token


def api_submit(api: Harness, token: str, command: list[str]) -> dict[str, Any]:
    """Submit *command* through the API; return the job."""
    body = {
        "program": command[0],
        "args": command[1:],
        "workdir": "/tmp",
        "output": "/dev/null",
        "mem": "100M",
    }
    response = api.client.post("/api/v1/jobs", headers=api.headers(token), json=body)
    assert response.status_code == 201, response.text
    job: dict[str, Any] = response.json()
    return job


def api_poll(
    api: Harness, token: str, job_id: str, done: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    """Poll the job until *done*, moving the app's clock past each refresh."""
    deadline = time.monotonic() + TIMEOUT
    while True:
        api.clock.advance(seconds=10)
        response = api.client.get(f"/api/v1/jobs/{job_id}", headers=api.headers(token))
        assert response.status_code == 200, response.text
        job: dict[str, Any] = response.json()
        if done(job):
            return job
        if job["final"] or time.monotonic() > deadline:
            pytest.fail(f"job {job_id}: {job}")
        time.sleep(0.5)


def test_api_runs_a_job_as_the_user(api: Harness) -> None:
    token = api_token(api)
    job = api_submit(api, token, ["id", "-un"])
    final = api_poll(api, token, job["id"], lambda j: j["final"])
    assert (final["status"], final["reason"]) == ("ENDED", "COMPLETED")
    assert job_field(job["scheduler_job_id"], "User") == "jane"


def test_api_reports_failure(api: Harness) -> None:
    token = api_token(api)
    job = api_submit(api, token, ["false"])
    final = api_poll(api, token, job["id"], lambda j: j["final"])
    assert final["reason"] == "FAILED"


def test_api_cancel(api: Harness) -> None:
    token = api_token(api)
    job = api_submit(api, token, ["sleep", "300"])
    api_poll(api, token, job["id"], lambda j: j["status"] == "RUNNING")
    response = api.client.delete(
        f"/api/v1/jobs/{job['id']}", headers=api.headers(token)
    )
    assert response.status_code == 202, response.text
    final = api_poll(api, token, job["id"], lambda j: j["final"])
    assert final["reason"] == "CANCELLED"


@pytest.mark.parametrize("user", ["root", "slurm"])
def test_api_refuses_system_accounts(api: Harness, user: str) -> None:
    response = api.client.post(
        "/api/v1/tokens",
        headers=api.headers(KC.token(sub=f"sub-{user}", preferred_username=user)),
        json={},
    )
    assert response.status_code == 403


def test_api_job_gets_the_fixed_environment(api: Harness) -> None:
    """The job finds programs by the gateway's PATH, gets the caller's
    variable, and none of what makes a program load other code."""
    token = api_token(api)
    out = f"/tmp/jobgate-env-{time.time_ns()}"
    script = f"umask 022; env > {out}"
    body = {
        "program": "sh",
        "args": ["-c", script],
        "environment": {"FREVA_RUN_TOKEN": "frt_test"},
        "workdir": "/tmp",
        "output": "/dev/null",
        "mem": "100M",
    }
    response = api.client.post("/api/v1/jobs", headers=api.headers(token), json=body)
    assert response.status_code == 201, response.text
    final = api_poll(api, token, response.json()["id"], lambda j: j["final"])
    assert final["reason"] == "COMPLETED"
    seen = dict(
        line.split("=", 1) for line in Path(out).read_text().splitlines() if "=" in line
    )
    assert seen["PATH"] == "/usr/local/bin:/usr/bin:/bin"
    assert seen["FREVA_RUN_TOKEN"] == "frt_test"
    assert "SLURM_JOB_ID" in seen  # the scheduler's own stay
    assert "LD_PRELOAD" not in seen and "PYTHONPATH" not in seen
