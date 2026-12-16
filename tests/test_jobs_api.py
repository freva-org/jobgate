"""The jobs API, against a fake Slurm (reflow's ``runner=``)."""

from __future__ import annotations

from typing import Any

import pytest
from conftest import KC, AppFactory, Harness

from jobgate.identity import SystemUser

JOB = {
    "program": "freva-client",
    "args": ["plugin", "run", "pca", "--year", "2020"],
    "name": "plugin",
}


def token_for(gw: Harness, user: str = "jane") -> str:
    """Return a gateway token of *user* through freva."""
    response = gw.client.post(
        "/api/v1/tokens",
        headers=gw.headers(KC.token(sub=f"sub-{user}", preferred_username=user)),
        json={},
    )
    assert response.status_code == 201, response.text
    token: str = response.json()["token"]
    return token


def submit(gw: Harness, token: str, **body: Any) -> dict[str, Any]:
    response = gw.client.post(
        "/api/v1/jobs", headers=gw.headers(token), json={**JOB, **body}
    )
    assert response.status_code == 201, response.text
    job: dict[str, Any] = response.json()
    return job


def get(gw: Harness, token: str, job_id: str) -> dict[str, Any]:
    response = gw.client.get(f"/api/v1/jobs/{job_id}", headers=gw.headers(token))
    assert response.status_code == 200, response.text
    job: dict[str, Any] = response.json()
    return job


# --- submitting -----------------------------------------------------------------


def test_submit(gw: Harness) -> None:
    job = submit(gw, token_for(gw))
    assert (job["status"], job["reason"], job["final"]) == (
        "QUEUED",
        "SUBMITTED",
        False,
    )
    assert job["outcome"] is None
    assert (job["user"], job["caller"], job["name"]) == ("jane", "freva", "plugin")
    assert job["scheduler"] == "slurm"
    [sbatch] = gw.slurm.ran("sbatch")
    assert sbatch[0] == "/usr/bin/sbatch"  # single-user: no sudo
    assert job["scheduler_job_id"] == "1001"
    assert sbatch[sbatch.index("--chdir") + 1] == "/home/jobgate"
    wrap = sbatch[sbatch.index("--wrap") + 1]
    assert wrap.startswith("/usr/bin/env -u LD_PRELOAD ")
    assert wrap.endswith(
        " PATH=/usr/local/bin:/usr/bin:/bin /opt/freva/bin/freva-client "
        "plugin run pca --year 2020"
    )


def test_submit_with_paths_and_resources(gw: Harness) -> None:
    submit(
        gw,
        token_for(gw),
        cpus=8,
        mem="16G",
        time="1-00:00:00",
        workdir="/work/ab1234",
        output="logs/%j.out",
        error="/work/ab1234/logs/%j.err",
    )
    [sbatch] = gw.slurm.ran("sbatch")
    args = {flag: sbatch[i + 1] for i, flag in enumerate(sbatch) if flag[:2] == "--"}
    assert args["--cpus-per-task"] == "8"
    assert args["--mem"] == "16G"
    assert args["--time"] == "1-00:00:00"
    assert args["--chdir"] == "/work/ab1234"
    assert args["--output"] == "logs/%j.out"
    assert args["--error"] == "/work/ab1234/logs/%j.err"


def test_account_and_queue_come_from_the_settings(make_app: AppFactory) -> None:
    gw = make_app(scheduler={"account": "bb1153", "queue": "shared"})
    submit(gw, token_for(gw))
    [sbatch] = gw.slurm.ran("sbatch")
    assert sbatch[sbatch.index("--account") + 1] == "bb1153"
    assert sbatch[sbatch.index("--partition") + 1] == "shared"


def test_allowed_submit_options(make_app: AppFactory) -> None:
    gw = make_app(scheduler={"allowed_submit_options": ["qos"]})
    submit(gw, token_for(gw), submit_options={"qos": "express"})
    [sbatch] = gw.slurm.ran("sbatch")
    assert sbatch[sbatch.index("--qos") + 1] == "express"


def test_queue_choice(make_app: AppFactory) -> None:
    gw = make_app(scheduler={"queue": "compute", "queues": ["shared"]})
    token = token_for(gw)
    submit(gw, token, queue="shared")
    submit(gw, token)
    first, second = gw.slurm.ran("sbatch")
    assert first[first.index("--partition") + 1] == "shared"
    assert second[second.index("--partition") + 1] == "compute"
    response = gw.client.post(
        "/api/v1/jobs", headers=gw.headers(token), json={**JOB, "queue": "gpu"}
    )
    assert response.status_code == 400
    assert "choose from compute, shared" in response.json()["detail"]


def test_account_is_fixed_in_single_user_mode(gw: Harness) -> None:
    response = gw.client.post(
        "/api/v1/jobs",
        headers=gw.headers(token_for(gw)),
        json={**JOB, "account": "ab1234"},
    )
    assert response.status_code == 400
    assert "single-user" in response.json()["detail"]


@pytest.mark.parametrize(
    ("body", "complaint"),
    [
        pytest.param({"program": ""}, "program", id="no-program"),
        pytest.param({"args": ["plugin", ""]}, "args", id="empty-arg"),
        pytest.param({"name": "a b"}, "name", id="name"),
        pytest.param({"cpus": 0}, "cpus", id="cpus"),
        pytest.param({"mem": "lots"}, "mem", id="mem"),
        pytest.param({"time": "tomorrow"}, "time", id="time"),
        pytest.param({"time_limit": "1:00"}, "time_limit", id="unknown-field"),
        pytest.param({"workdir": "relative/dir"}, "workdir", id="workdir"),
        pytest.param({"submit_options": {"qos": "x"}}, "not allowed", id="option"),
        pytest.param({"submit_options": {"account": "x"}}, "not allowed", id="account"),
        pytest.param({"submit_options": {"--uid": "0"}}, "submit_options", id="uid"),
    ],
)
def test_bad_requests(gw: Harness, body: dict[str, Any], complaint: str) -> None:
    response = gw.client.post(
        "/api/v1/jobs", headers=gw.headers(token_for(gw)), json={**JOB, **body}
    )
    assert response.status_code == 400, response.text
    assert complaint in response.text
    assert gw.slurm.ran("sbatch") == []


def test_scheduler_refusal(gw: Harness) -> None:
    token = token_for(gw)
    gw.slurm.refuse = "sbatch: error: Batch job submission failed: Invalid account"
    response = gw.client.post("/api/v1/jobs", headers=gw.headers(token), json=JOB)
    assert response.status_code == 502
    assert "Invalid account" in response.json()["detail"]
    gw.slurm.refuse = ""
    listed = gw.client.get("/api/v1/jobs", headers=gw.headers(token)).json()
    assert listed == []  # nothing recorded


def test_needs_both_credentials(gw: Harness) -> None:
    token = token_for(gw)
    assert (
        gw.client.post("/api/v1/jobs", headers=gw.caller(), json=JOB).status_code == 401
    )
    no_caller = {"Authorization": f"Bearer {token}"}
    assert (
        gw.client.post("/api/v1/jobs", headers=no_caller, json=JOB).status_code == 401
    )
    assert gw.slurm.ran("sbatch") == []


# --- multi-user mode ---------------------------------------------------------------


MULTI = {"mode": "multi-user", "multi_user": {"allowed_groups": ["hpc"]}}


def test_multi_user_submits_through_sudo(make_app: AppFactory) -> None:
    gw = make_app(**MULTI)
    gw.users["jane"] = SystemUser("jane", 1001, frozenset({"hpc"}), home="/home/jane")
    submit(gw, token_for(gw))
    [sbatch] = gw.slurm.ran("sbatch")
    assert sbatch[:6] == ["/usr/bin/sudo", "-n", "-u", "jane", "--", "/usr/bin/sbatch"]
    assert sbatch[sbatch.index("--chdir") + 1] == "/home/jane"


def test_multi_user_may_choose_the_account(make_app: AppFactory) -> None:
    gw = make_app(**MULTI, scheduler={"account": "bb1153"})
    gw.users["jane"] = SystemUser("jane", 1001, frozenset({"hpc"}), home="/home/jane")
    token = token_for(gw)
    submit(gw, token, account="ab1234")
    submit(gw, token)
    first, second = gw.slurm.ran("sbatch")
    assert first[first.index("--account") + 1] == "ab1234"
    assert second[second.index("--account") + 1] == "bb1153"


def test_multi_user_checks_the_user_again(make_app: AppFactory) -> None:
    gw = make_app(**MULTI)
    gw.users["jane"] = SystemUser("jane", 1001, frozenset({"hpc"}), home="/home/jane")
    token = token_for(gw)
    gw.users["jane"] = SystemUser("jane", 1001, frozenset({"other"}), home="/home/jane")
    response = gw.client.post("/api/v1/jobs", headers=gw.headers(token), json=JOB)
    assert response.status_code == 403
    assert gw.slurm.ran("sbatch") == []


# --- states -----------------------------------------------------------------------


def test_state_is_cached_between_refreshes(gw: Harness) -> None:
    token = token_for(gw)
    job = submit(gw, token)
    gw.slurm.states[job["scheduler_job_id"]] = "RUNNING"
    assert get(gw, token, job["id"])["status"] == "QUEUED"  # still fresh
    assert gw.slurm.ran("sacct") == []
    gw.clock.advance(seconds=10)
    assert get(gw, token, job["id"])["status"] == "RUNNING"
    assert get(gw, token, job["id"])["status"] == "RUNNING"
    assert len(gw.slurm.ran("sacct")) == 1  # once per interval


def test_ended_job_is_final_and_left_alone(gw: Harness) -> None:
    token = token_for(gw)
    job = submit(gw, token)
    slurm_id = job["scheduler_job_id"]
    gw.slurm.states[slurm_id] = "FAILED"
    gw.clock.advance(seconds=10)
    ended = get(gw, token, job["id"])
    assert (ended["status"], ended["reason"], ended["final"]) == (
        "ENDED",
        "FAILED",
        True,
    )
    assert ended["ended_at"] is not None and ended["outcome"] == "failed"
    queries = len(gw.slurm.commands)
    gw.clock.advance(days=30)
    assert get(gw, token, job["id"])["reason"] == "FAILED"
    assert len(gw.slurm.commands) == queries


def test_unreachable_scheduler_keeps_the_last_state(gw: Harness) -> None:
    token = token_for(gw)
    job = submit(gw, token)
    gw.slurm.states[job["scheduler_job_id"]] = "RUNNING"
    gw.clock.advance(seconds=10)
    running = get(gw, token, job["id"])
    gw.slurm.refuse = "squeue: error: Unable to contact slurm controller"
    gw.clock.advance(seconds=10)
    later = get(gw, token, job["id"])
    assert later["status"] == "RUNNING"
    assert later["updated_at"] == running["updated_at"]


def test_list_is_newest_first_and_refreshed(gw: Harness) -> None:
    token = token_for(gw)
    first = submit(gw, token)
    gw.clock.advance(seconds=1)
    second = submit(gw, token)
    gw.slurm.states[first["scheduler_job_id"]] = "COMPLETED"
    gw.slurm.states[second["scheduler_job_id"]] = "RUNNING"
    gw.clock.advance(seconds=10)
    listed = gw.client.get("/api/v1/jobs", headers=gw.headers(token)).json()
    assert [j["id"] for j in listed] == [second["id"], first["id"]]
    assert [j["status"] for j in listed] == ["RUNNING", "ENDED"]
    limited = gw.client.get("/api/v1/jobs?limit=1", headers=gw.headers(token)).json()
    assert [j["id"] for j in limited] == [second["id"]]


def test_jobs_are_private(gw: Harness) -> None:
    jane = token_for(gw, "jane")
    joe = token_for(gw, "joe")
    job = submit(gw, jane)
    for method in (gw.client.get, gw.client.delete):
        response = method(f"/api/v1/jobs/{job['id']}", headers=gw.headers(joe))
        assert response.status_code == 404
    assert gw.client.get("/api/v1/jobs", headers=gw.headers(joe)).json() == []
    assert gw.slurm.ran("scancel") == []


# --- cancelling -------------------------------------------------------------------


def test_cancel(gw: Harness) -> None:
    token = token_for(gw)
    job = submit(gw, token)
    response = gw.client.delete(f"/api/v1/jobs/{job['id']}", headers=gw.headers(token))
    assert response.status_code == 202
    cancelled = response.json()
    assert (cancelled["status"], cancelled["reason"]) == ("ENDED", "CANCELLED")
    assert cancelled["outcome"] == "cancelled"
    assert cancelled["final"]
    [scancel] = gw.slurm.ran("scancel")
    assert scancel == ["/usr/bin/scancel", job["scheduler_job_id"]]
    # Again: the job has ended, nothing to do.
    again = gw.client.delete(f"/api/v1/jobs/{job['id']}", headers=gw.headers(token))
    assert again.status_code == 202
    assert len(gw.slurm.ran("scancel")) == 1


def test_cancel_refused(gw: Harness) -> None:
    token = token_for(gw)
    job = submit(gw, token)
    gw.slurm.refuse_cancel = "scancel: error: Kill job error: Access/permission denied"
    response = gw.client.delete(f"/api/v1/jobs/{job['id']}", headers=gw.headers(token))
    assert response.status_code == 502
    assert "permission denied" in response.json()["detail"]


def test_unknown_job(gw: Harness) -> None:
    token = token_for(gw)
    for method in (gw.client.get, gw.client.delete):
        assert method("/api/v1/jobs/nope", headers=gw.headers(token)).status_code == 404


# --- what may run, and the audit log ----------------------------------------------


def test_program_not_allowed(gw: Harness) -> None:
    token = token_for(gw)
    response = gw.client.post(
        "/api/v1/jobs",
        headers=gw.headers(token),
        json={**JOB, "program": "python", "args": ["-c", "print(1)"]},
    )
    assert response.status_code == 403
    assert "may: freva-client" in response.json()["detail"]
    assert gw.slurm.ran("sbatch") == []
    [entry] = gw.audit(action="job.submit")
    assert (entry.outcome, entry.user, entry.caller) == ("refused", "jane", "freva")
    assert entry.detail["program"] == "python" and entry.detail["status"] == 403


def test_run_token_reaches_the_job_but_not_the_audit_log(gw: Harness) -> None:
    job = submit(gw, token_for(gw), environment={"FREVA_RUN_TOKEN": "frt_secret"})
    [sbatch] = gw.slurm.ran("sbatch")
    assert "FREVA_RUN_TOKEN=frt_secret" in sbatch[sbatch.index("--wrap") + 1]
    [entry] = gw.audit(action="job.submit")
    assert entry.outcome == "ok" and entry.job_id == job["id"]
    assert entry.scheduler_job_id == job["scheduler_job_id"]
    assert entry.detail["environment"] == ["FREVA_RUN_TOKEN"]
    assert "frt_secret" not in repr(entry)


def test_the_audit_log_follows_a_session(gw: Harness) -> None:
    created = gw.new_token(label="web")
    token = created["token"]
    job = submit(gw, token)
    gw.client.delete(f"/api/v1/jobs/{job['id']}", headers=gw.headers(token))
    gw.client.delete(f"/api/v1/tokens/{created['id']}", headers=gw.headers(token))
    actions = [(e.action, e.outcome) for e in gw.audit()]
    assert actions == [
        ("token.create", "ok"),
        ("job.submit", "ok"),
        ("job.cancel", "ok"),
        ("token.revoke", "ok"),
    ]
    first = gw.audit()[0]
    assert first.token_id == created["id"] and first.detail["label"] == "web"
    assert first.client  # the test client's address


def test_refusals_are_audited_once_the_caller_is_known(gw: Harness) -> None:
    # A wrong caller token: turned away, nothing written.
    response = gw.client.post(
        "/api/v1/jobs", headers=gw.headers("jg_x", caller="jgc_wrong"), json=JOB
    )
    assert response.status_code == 401
    # The right caller, a bad gateway token: written, without a user.
    response = gw.client.post("/api/v1/jobs", headers=gw.headers("jg_x"), json=JOB)
    assert response.status_code == 401
    [entry] = gw.audit()
    assert (entry.action, entry.outcome, entry.caller, entry.user) == (
        "job.submit",
        "refused",
        "freva",
        None,
    )


def test_scheduler_failures_are_audited_as_failed(gw: Harness) -> None:
    token = token_for(gw)
    gw.slurm.refuse = "sbatch: error: Batch job submission failed"
    response = gw.client.post("/api/v1/jobs", headers=gw.headers(token), json=JOB)
    assert response.status_code == 502
    [entry] = gw.audit(action="job.submit")
    assert entry.outcome == "failed" and "submission failed" in entry.detail["reason"]


def test_cancel_and_revoke_refusals_are_audited(gw: Harness) -> None:
    token = token_for(gw)
    assert (
        gw.client.delete("/api/v1/jobs/nope", headers=gw.headers(token)).status_code
        == 404
    )
    assert (
        gw.client.delete("/api/v1/tokens/nope", headers=gw.headers(token)).status_code
        == 404
    )
    refused = [(e.action, e.job_id or e.token_id) for e in gw.audit(outcome="refused")]
    assert refused == [("job.cancel", "nope"), ("token.revoke", "nope")]


def test_token_refusal_is_audited(gw: Harness) -> None:
    gw.exchange.claims = {"azp": "jobgate", "realm_access": {"roles": []}}
    response = gw.client.post("/api/v1/tokens", headers=gw.headers(KC.token()), json={})
    assert response.status_code == 403
    [entry] = gw.audit()
    assert (entry.action, entry.outcome) == ("token.create", "refused")
    assert entry.user is None and entry.detail["status"] == 403
