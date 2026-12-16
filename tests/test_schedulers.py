"""The scheduler table, and the files in contrib/ that must agree with it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from jobgate.schedulers import JOB_ID, SCHEDULERS, with_job_id

SUDOERS = Path(__file__).parent.parent / "contrib" / "sudoers"


@pytest.mark.parametrize("name", sorted(SCHEDULERS))
def test_sudo_rule_names_the_commands(name: str) -> None:
    """Each scheduler's sudoers example allows exactly its usual commands."""
    rule = (SUDOERS / ("jobgate" if name == "slurm" else f"jobgate-{name}")).read_text()
    match = re.search(r"^Cmnd_Alias JOBGATE_SCHEDULER = (.+)$", rule, re.MULTILINE)
    assert match is not None
    allowed = [path.strip() for path in match.group(1).split(",")]
    assert allowed == list(SCHEDULERS[name].commands.values())


@pytest.mark.parametrize("name", sorted(SCHEDULERS))
def test_commands_are_absolute(name: str) -> None:
    assert all(path.startswith("/") for path in SCHEDULERS[name].commands.values())


def test_job_id_is_written_for_each() -> None:
    written = {
        name: with_job_id(f"run-{JOB_ID}.out", kind, "output")
        for name, kind in SCHEDULERS.items()
        if kind.job_id is not None
    }
    assert written == {
        "slurm": "run-%j.out",
        "lsf": "run-%J.out",
        "sge": "run-$JOB_ID.out",
        "flux": "run-{{id}}.out",
    }


def test_only_slurm_and_pbs_are_tried_on_a_real_one() -> None:
    assert {name for name, kind in SCHEDULERS.items() if kind.tested} == {
        "slurm",
        "pbs",
    }
