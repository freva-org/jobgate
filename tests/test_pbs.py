"""The jobs API on the PBS of ``dev-env/compose.yaml`` (``just test-pbs``).

Runs as the user ``jobgate`` inside the PBS container (OpenPBS), in
multi-user mode: jobgate submits for jane through ``sudo -n -u jane --``.
Skipped unless ``JOBGATE_TEST_PBS`` is set.
"""

from __future__ import annotations

import getpass
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import KC, AppFactory, Harness, running

pytestmark = pytest.mark.skipif(
    not os.environ.get("JOBGATE_TEST_PBS"), reason="set JOBGATE_TEST_PBS"
)

#: Long enough for a few scheduler passes (every 5 s) and a walltime kill.
TIMEOUT = 90.0
#: Where the jobs may write: like /tmp, mode 1777 (the entrypoint makes it).
JOBS = Path("/tmp/jobgate")
MULTI_USER = {
    "mode": "multi-user",
    "multi_user": {"allowed_groups": ["hpc"]},
    "scheduler": {"type": "pbs"},
}


@pytest.fixture(autouse=True, scope="module")
def _as_jobgate() -> None:
    """Refuse to run as anyone but the service user: the sudo rule is its."""
    if getpass.getuser() != "jobgate":
        pytest.fail("run as the user jobgate in the PBS container: just test-pbs")


@pytest.fixture
def api(make_app: AppFactory) -> Harness:
    """jobgate in multi-user mode, on this container's PBS."""
    return make_app(
        real_scheduler=True, **MULTI_USER, **running("sh", "true", "false", "sleep")
    )


def token(api: Harness, user: str = "jane") -> str:
    """Return a gateway token of *user*."""
    response = api.client.post(
        "/api/v1/tokens",
        headers=api.headers(KC.token(sub=f"sub-{user}", preferred_username=user)),
        json={},
    )
    assert response.status_code == 201, response.text
    secret: str = response.json()["token"]
    return secret


def submit(api: Harness, secret: str, command: list[str], **body: Any) -> Any:
    """Submit *command* through the API; return the response."""
    job = {
        "program": command[0],
        "args": command[1:],
        "workdir": str(JOBS),
        "mem": "100M",
        **body,
    }
    return api.client.post("/api/v1/jobs", headers=api.headers(secret), json=job)


def poll(
    api: Harness, secret: str, job_id: str, done: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    """Poll the job until *done*, moving the app's clock past each refresh."""
    deadline = time.monotonic() + TIMEOUT
    while True:
        api.clock.advance(seconds=10)
        response = api.client.get(f"/api/v1/jobs/{job_id}", headers=api.headers(secret))
        assert response.status_code == 200, response.text
        job: dict[str, Any] = response.json()
        if done(job):
            return job
        if job["final"] or time.monotonic() > deadline:
            pytest.fail(f"job {job_id}: {job}")
        time.sleep(1)


def test_runs_as_the_user_in_its_workdir(api: Harness) -> None:
    secret = token(api)
    # PBS writes -o files readable by the job's user alone: the job writes
    # one that jobgate may read.
    out = f"pbs-test-{time.time_ns()}.txt"
    script = f"umask 022; (id -un; pwd) > {out}"
    response = submit(api, secret, ["sh", "-c", script], output="/dev/null")
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["scheduler"] == "pbs"
    final = poll(api, secret, job["id"], lambda j: j["final"])
    assert (final["reason"], final["outcome"]) == ("COMPLETED", "completed")
    assert (JOBS / out).read_text().split() == ["jane", str(JOBS)]


def test_failure(api: Harness) -> None:
    secret = token(api)
    job = submit(api, secret, ["false"], output="/dev/null").json()
    final = poll(api, secret, job["id"], lambda j: j["final"])
    assert (final["reason"], final["outcome"]) == ("FAILED", "failed")


def test_walltime(api: Harness) -> None:
    secret = token(api)
    job = submit(api, secret, ["sleep", "300"], time="00:00:05", output="/dev/null")
    final = poll(api, secret, job.json()["id"], lambda j: j["final"])
    assert (final["reason"], final["outcome"]) == ("TIMEOUT", "timeout")


def test_cancel_a_running_job(api: Harness) -> None:
    secret = token(api)
    job = submit(api, secret, ["sleep", "300"], output="/dev/null").json()
    poll(api, secret, job["id"], lambda j: j["status"] == "RUNNING")
    response = api.client.delete(
        f"/api/v1/jobs/{job['id']}", headers=api.headers(secret)
    )
    assert response.status_code == 202, response.text
    final = poll(api, secret, job["id"], lambda j: j["final"])
    assert (final["reason"], final["outcome"]) == ("CANCELLED", "cancelled")


def test_job_id_in_a_file_name_is_refused(api: Harness) -> None:
    response = submit(api, token(api), ["true"], output="run-%j.out")
    assert response.status_code == 400
    assert "PBS can't put the job's id" in response.json()["detail"]


def test_allowed_options_reach_qsub(make_app: AppFactory) -> None:
    """A one-letter option the gateway allows reaches qsub as that option."""
    scheduler = {"type": "pbs", "allowed_submit_options": ["p"]}
    api = make_app(
        real_scheduler=True,
        **{**MULTI_USER, "scheduler": scheduler},
        **running("sh", "true", "false", "sleep"),
    )
    secret = token(api)
    job = submit(api, secret, ["true"], output="/dev/null", submit_options={"p": "10"})
    assert job.status_code == 201, job.text
    final = poll(api, secret, job.json()["id"], lambda j: j["final"])
    assert final["outcome"] == "completed"
    refused = submit(api, secret, ["true"], submit_options={"P": "proj"})
    assert refused.status_code == 400
