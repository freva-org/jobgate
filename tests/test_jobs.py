"""The job request: its schema, and turning it into reflow's resources."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec
import pytest
from conftest import make_settings
from reflow.executors.util import CommandResult, ExecutorError

from jobgate.jobs import (
    ENV,
    _scheduler_failed,
    command_for,
    executor_for,
    resources_for,
)
from jobgate.models import JobRequest

HOME = "/home/jane"


def decode(**body: Any) -> JobRequest:
    """Decode a request body as the app does, schema checks included."""
    return msgspec.convert(
        {"program": "freva-client", "args": ["plugin", "run", "pca"], **body},
        JobRequest,
    )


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
        {"args": ["plugin", "a\0b"]},
        {"program": ""},
        {"program": "a\nb"},
        {"command": ["true"]},  # the old field
        {"environment": {"1BAD": "x"}},
        {"environment": {"GOOD": "a\0b"}},
        {"time": "1:2:3:4"},
        {"mem": "0G"},
        {"output": "a\nb"},
        {"cpus": 5000},
        {"name": "-starts-with-dash"},
        {"queue": "two words"},
        {"partition": "compute"},  # the old name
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
    assert resources.submit_options == {} and resources.workdir == Path(HOME)
    assert (resources.job_name, resources.cpus, resources.mem) == ("jobgate", 1, "1G")
    assert (resources.time_limit, resources.output_path) == ("00:30:00", None)


def test_output_relative_to_workdir() -> None:
    resources = resources_for(decode(output="out/%j.log"), make_settings(), home=HOME)
    assert resources.output_path == Path("out/%j.log")


def test_a_user_without_home_must_give_a_workdir() -> None:
    with pytest.raises(ValueError, match="workdir"):
        resources_for(decode(), make_settings(), home="")
    chosen = resources_for(decode(workdir="/scratch/x"), make_settings(), home="")
    assert chosen.workdir == Path("/scratch/x")


def test_queues() -> None:
    scheduler = {"queue": "compute", "queues": ["shared"]}
    assert options(decode(), scheduler=scheduler)["queue"] == "compute"
    chosen = options(decode(queue="shared"), scheduler=scheduler)
    assert chosen["queue"] == "shared"
    with pytest.raises(ValueError, match="choose from compute, shared"):
        options(decode(queue="gpu"), scheduler=scheduler)
    with pytest.raises(ValueError, match="isn't offered here$"):
        options(decode(queue="gpu"))  # the gateway offers none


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


@pytest.mark.parametrize(
    ("scheduler", "name"),
    [
        ("slurm", "account"),
        ("slurm", "uid"),
        ("slurm", "--uid"),
        ("slurm", "chdir"),
        ("slurm", "job_name"),  # either spelling
        ("pbs", "u"),  # runs it as another user
        ("pbs", "W"),  # group_list, sandbox, ...
        ("pbs", "walltime"),
        ("lsf", "E"),  # runs a command before the job
        ("sge", "wd"),
        ("flux", "setattr"),
    ],
)
def test_forbidden_options_cant_be_allowed(scheduler: str, name: str) -> None:
    with pytest.raises(ValueError):
        make_settings(scheduler={"type": scheduler, "allowed_submit_options": [name]})


def test_options_are_spelled_as_the_scheduler_does() -> None:
    """PBS's -p and -P differ: names are compared as given."""
    settings = {"scheduler": {"type": "pbs", "allowed_submit_options": ["P", "place"]}}
    got = options(decode(submit_options={"P": "proj", "place": "scatter"}), **settings)
    assert got == {"P": "proj", "place": "scatter"}
    with pytest.raises(ValueError, match="'p' is not allowed"):
        options(decode(submit_options={"p": "10"}), **settings)


# --- every scheduler ------------------------------------------------------------


@pytest.mark.parametrize(
    ("scheduler", "written"),
    [
        ("slurm", "logs/%j.out"),
        ("lsf", "logs/%J.out"),
        ("sge", "logs/$JOB_ID.out"),
        ("flux", "logs/{{id}}.out"),
    ],
)
def test_job_id_in_file_names(scheduler: str, written: str) -> None:
    settings = make_settings(scheduler={"type": scheduler})
    resources = resources_for(decode(output="logs/%j.out"), settings, home=HOME)
    assert resources.output_path == Path(written)


def test_pbs_cant_name_files_by_job_id() -> None:
    settings = make_settings(scheduler={"type": "pbs"})
    with pytest.raises(ValueError, match="error: PBS can't put the job's id"):
        resources_for(decode(error="logs/%j.err"), settings, home=HOME)
    plain = resources_for(decode(output="logs/run.out"), settings, home=HOME)
    assert plain.output_path == Path("logs/run.out")


@pytest.mark.parametrize(
    ("scheduler", "first"),
    [
        ("slurm", "/usr/bin/sbatch"),
        ("pbs", "/opt/pbs/bin/qsub"),
        ("lsf", "/usr/bin/bsub"),
        ("sge", "/usr/bin/qsub"),
        ("flux", "/usr/bin/flux"),
    ],
)
def test_each_scheduler_submits_with_its_own_command(
    scheduler: str, first: str
) -> None:
    settings = make_settings(scheduler={"type": scheduler, "queue": "compute"})
    request = decode(mem="8G", time="1-00:00:00", queue="compute")
    command = executor_for(settings, "jane").build_submit(
        resources_for(request, settings, home=HOME), ["model"]
    )
    assert command[0] == first
    assert command[-1] == "model"


def test_command_paths_from_the_settings() -> None:
    settings = make_settings(
        scheduler={"type": "pbs", "commands": {"qsub": "/usr/local/pbs/bin/qsub"}}
    )
    paths = settings.scheduler.command_paths()
    assert paths == {
        "qsub": "/usr/local/pbs/bin/qsub",
        "qdel": "/opt/pbs/bin/qdel",
        "qstat": "/opt/pbs/bin/qstat",
    }


@pytest.mark.parametrize(
    ("commands", "message"),
    [
        ({"sbatch": "/usr/bin/sbatch"}, "commands: sbatch: not PBS's"),
        ({"qsub": "qsub"}, "commands.qsub: give an absolute path"),
    ],
)
def test_bad_commands(commands: dict[str, str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        make_settings(scheduler={"type": "pbs", "commands": commands})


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


# --- what a job runs --------------------------------------------------------------

UNSET = [arg for name in make_settings().job_unset_environment for arg in ("-u", name)]


def test_command_runs_the_configured_program_with_a_fixed_path() -> None:
    command = command_for(decode(), make_settings(), "freva")
    assert command == [
        ENV,
        *UNSET,
        "PATH=/usr/local/bin:/usr/bin:/bin",
        "/opt/freva/bin/freva-client",
        "plugin",
        "run",
        "pca",
    ]


def test_command_sets_the_variables_the_caller_may_set() -> None:
    request = decode(environment={"FREVA_RUN_TOKEN": "frt_x y"})
    command = command_for(request, make_settings(), "freva")
    assert "FREVA_RUN_TOKEN=frt_x y" in command
    assert command.index("FREVA_RUN_TOKEN=frt_x y") < command.index(
        "/opt/freva/bin/freva-client"
    )


def test_fixed_environment_wins_and_is_configurable() -> None:
    settings = make_settings(
        job_environment={"PATH": "/opt/freva/bin:/usr/bin", "LANG": "C.UTF-8"},
        job_unset_environment=["LD_PRELOAD"],
    )
    command = command_for(decode(), settings, "freva")
    assert command[:5] == [
        ENV,
        "-u",
        "LD_PRELOAD",
        "PATH=/opt/freva/bin:/usr/bin",
        "LANG=C.UTF-8",
    ]


@pytest.mark.parametrize(
    ("body", "caller", "complaint"),
    [
        pytest.param(
            {"program": "python"}, "freva", "not one freva may run", id="other-callers"
        ),
        pytest.param(
            {"program": "/opt/freva/bin/freva-client"}, "freva", "not one", id="path"
        ),
        pytest.param({"program": "rm"}, "freva", "may: freva-client", id="unknown"),
        pytest.param(
            {"args": ["databrowser"]},
            "freva",
            "only as freva-client plugin",
            id="prefix",
        ),
        pytest.param(
            {"args": []}, "freva", "only as freva-client plugin", id="no-args"
        ),
        pytest.param(
            {"environment": {"OTHER": "x"}}, "freva", "may not set OTHER", id="env"
        ),
        pytest.param(
            {"environment": {"PATH": "/tmp"}},
            "freva",
            "may not set PATH",
            id="path-env",
        ),
        pytest.param({"program": "freva-client"}, "claw", "may: python", id="claw"),
        pytest.param(
            {"program": "python", "environment": {"X": "1"}},
            "claw",
            "may not set X",
            id="claw-env",
        ),
    ],
)
def test_command_refused(body: dict[str, Any], caller: str, complaint: str) -> None:
    with pytest.raises(ValueError, match=complaint):
        command_for(decode(**body), make_settings(), caller)


def test_a_program_without_prefix_takes_any_arguments() -> None:
    command = command_for(
        decode(program="python", args=["-c", "1"]), make_settings(), "claw"
    )
    assert command[-3:] == ["/usr/bin/python3", "-c", "1"]


def test_any_command_runs_absolute_paths_only() -> None:
    settings = make_settings(
        callers={
            "dev": {
                "token_sha256": ["a" * 64],
                "clients": ["dev"],
                "programs": [],
                "allow_any_command": True,
            }
        }
    )
    command = command_for(decode(program="/usr/bin/hostname", args=[]), settings, "dev")
    assert command[-1] == "/usr/bin/hostname"
    with pytest.raises(ValueError, match="not one dev may run"):
        command_for(decode(program="hostname", args=[]), settings, "dev")
