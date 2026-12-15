"""The job request: its schema, and turning it into reflow's resources."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec
import pytest
from conftest import make_settings
from reflow.executors.util import CommandResult, ExecutorError

from jobgate.jobs import _scheduler_failed, executor_for, resources_for
from jobgate.models import JobRequest

HOME = "/home/jane"


def decode(**body: Any) -> JobRequest:
    """Decode a request body as the app does, schema checks included."""
    return msgspec.convert({"command": ["true"], **body}, JobRequest)


# --- the schema ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "time", ["30", "30:00", "12:00:00", "1-00", "1-12:00", "7-00:00:00"]
)
def test_slurm_time_formats(time: str) -> None:
    assert decode(time=time).time == time


@pytest.mark.parametrize("mem", ["500", "500M", "4G", "1T"])
def test_memory_formats(mem: str) -> None:
    assert decode(mem=mem).mem == mem


@pytest.mark.parametrize(
    "body",
    [
        {"command": ["echo", "a\0b"]},
        {"time": "1:2:3:4"},
        {"mem": "0G"},
        {"output": "a\nb"},
        {"cpus": 5000},
        {"name": "-starts-with-dash"},
        {"partition": "two words"},
        {"submit_options": {"qos": 1}},
        {"job_name": "old-field-name"},
    ],
)
def test_refused_by_the_schema(body: dict[str, Any]) -> None:
    with pytest.raises(msgspec.ValidationError):
        decode(**body)


# --- the gateway's rules ----------------------------------------------------------


def options(request: JobRequest, **settings: Any) -> dict[str, Any]:
    return resources_for(request, make_settings(**settings), home=HOME).submit_options


def test_defaults() -> None:
    resources = resources_for(decode(), make_settings(), home=HOME)
    assert resources.submit_options == {"chdir": HOME}
    assert (resources.job_name, resources.cpus, resources.mem) == ("jobgate", 1, "1G")
    assert (resources.time_limit, resources.output_path) == ("00:30:00", None)


def test_output_relative_to_workdir() -> None:
    resources = resources_for(decode(output="out/%j.log"), make_settings(), home=HOME)
    assert resources.output_path == Path("out/%j.log")


def test_a_user_without_home_must_give_a_workdir() -> None:
    with pytest.raises(ValueError, match="workdir"):
        resources_for(decode(), make_settings(), home="")
    assert options(decode(workdir="/scratch/x"))["chdir"] == "/scratch/x"


def test_partitions() -> None:
    scheduler = {"partition": "compute", "partitions": ["shared"]}
    assert options(decode(), scheduler=scheduler)["partition"] == "compute"
    chosen = options(decode(partition="shared"), scheduler=scheduler)
    assert chosen["partition"] == "shared"
    with pytest.raises(ValueError, match="choose from compute, shared"):
        options(decode(partition="gpu"), scheduler=scheduler)
    with pytest.raises(ValueError, match="isn't offered here$"):
        options(decode(partition="gpu"))  # the gateway offers none


def test_accounts() -> None:
    multi = {"mode": "multi-user", "multi_user": {"allowed_groups": ["hpc"]}}
    assert "account" not in options(decode())
    assert options(decode(), scheduler={"account": "bb1153"})["account"] == "bb1153"
    assert options(decode(account="ab1234"), **multi)["account"] == "ab1234"
    with pytest.raises(ValueError, match="single-user"):
        options(decode(account="ab1234"))


def test_submit_options_by_either_spelling() -> None:
    scheduler = {"allowed_submit_options": ["mail-type"]}
    got = options(decode(submit_options={"mail_type": "END"}), scheduler=scheduler)
    assert got["mail_type"] == "END"


@pytest.mark.parametrize("name", ["account", "uid", "--uid", "chdir", "Qos"])
def test_forbidden_options_cant_be_allowed(name: str) -> None:
    with pytest.raises(ValueError):
        make_settings(scheduler={"allowed_submit_options": [name]})


# --- executor and errors -----------------------------------------------------------


def test_executor_prefix_by_mode() -> None:
    assert executor_for(make_settings(), "jane").prefix == ()
    multi = executor_for(
        make_settings(mode="multi-user", multi_user={"allowed_groups": ["hpc"]}), "jane"
    )
    assert list(multi.prefix) == ["/usr/bin/sudo", "-n", "-u", "jane", "--"]


def test_scheduler_failures_say_what_happened() -> None:
    missing = _scheduler_failed(FileNotFoundError("no sbatch"))
    assert (missing.status_code, "no sbatch" in missing.detail) == (502, True)
    silent = _scheduler_failed(
        ExecutorError(CommandResult(cmd=[], stdout="", stderr="", returncode=3))
    )
    assert "exit 3" in silent.detail
