"""What jobgate needs to know about each scheduler, and nothing else does.

reflow talks to the schedulers; this table says, per scheduler, which
commands it runs (and where they usually are), which submit options a
caller may never set, and how a job's id is written in an output file
name. The rest of jobgate asks `SCHEDULERS` and stays the same for all.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from reflow.executors import Executor
from reflow.executors.flux import FluxExecutor
from reflow.executors.lsf import LSFExecutor
from reflow.executors.pbs import PBSExecutor
from reflow.executors.sge import SGEExecutor
from reflow.executors.slurm import SlurmExecutor
from reflow.executors.util import Runner

SchedulerType = Literal["slurm", "pbs", "lsf", "sge", "flux"]

#: In ``output`` and ``error``: stands for the job's id, on every scheduler
#: that can put it into a file name.
JOB_ID = "%j"


@dataclass(frozen=True)
class Scheduler:
    """One scheduler, as jobgate sees it."""

    title: str
    """Its name for people: ``Slurm``, ``PBS``."""

    commands: Mapping[str, str]
    """The commands jobgate runs, with their usual absolute paths."""

    forbidden: frozenset[str]
    """Submit options callers may never set: jobgate sets them, or they
    change who the job runs as, what it runs or where its output goes."""

    job_id: str | None
    """How `JOB_ID` is written in a file name; ``None``: it can't be."""

    executor: Callable[[Mapping[str, str], Runner | None], Executor]
    """Build reflow's executor from the commands' paths."""

    tested: bool
    """Whether jobgate's tests run against a real one (a dev container)."""


def _slurm(paths: Mapping[str, str], runner: Runner | None) -> Executor:
    return SlurmExecutor(
        mode="sbatch",
        sbatch=paths["sbatch"],
        scancel=paths["scancel"],
        sacct=paths["sacct"],
        squeue=paths["squeue"],
        runner=runner,
    )


def _pbs(paths: Mapping[str, str], runner: Runner | None) -> Executor:
    # array_flag given: jobgate submits no arrays, and reflow would ask qstat.
    return PBSExecutor(
        mode="qsub",
        qsub=paths["qsub"],
        qdel=paths["qdel"],
        qstat=paths["qstat"],
        array_flag="-J",
        runner=runner,
    )


def _lsf(paths: Mapping[str, str], runner: Runner | None) -> Executor:
    return LSFExecutor(
        mode="bsub",
        bsub=paths["bsub"],
        bkill=paths["bkill"],
        bjobs=paths["bjobs"],
        runner=runner,
    )


def _sge(paths: Mapping[str, str], runner: Runner | None) -> Executor:
    return SGEExecutor(
        mode="qsub",
        qsub=paths["qsub"],
        qdel=paths["qdel"],
        qstat=paths["qstat"],
        qacct=paths["qacct"],
        runner=runner,
    )


def _flux(paths: Mapping[str, str], runner: Runner | None) -> Executor:
    return FluxExecutor(mode="flux", flux=paths["flux"], runner=runner)


SCHEDULERS: Mapping[str, Scheduler] = {
    "slurm": Scheduler(
        title="Slurm",
        commands={
            "sbatch": "/usr/bin/sbatch",
            "scancel": "/usr/bin/scancel",
            "sacct": "/usr/bin/sacct",
            "squeue": "/usr/bin/squeue",
        },
        forbidden=frozenset(
            {
                "account",
                "array",
                "chdir",
                "error",
                "gid",
                "output",
                "partition",
                "uid",
                "wrap",
                "job-name",
                "input",
            }
        ),
        job_id="%j",
        executor=_slurm,
        tested=True,
    ),
    "pbs": Scheduler(
        title="PBS",  # PBS Pro and OpenPBS
        commands={
            "qsub": "/opt/pbs/bin/qsub",
            "qdel": "/opt/pbs/bin/qdel",
            "qstat": "/opt/pbs/bin/qstat",
        },
        forbidden=frozenset(
            {
                "A",
                "e",
                "o",
                "q",
                "N",
                "J",
                "t",
                "u",
                "W",
                "I",
                "X",
                "S",
                "V",
                "v",
                "ncpus",
                "mem",
                "walltime",
            }
        ),
        job_id=None,  # qsub expands nothing in -o and -e
        executor=_pbs,
        tested=True,
    ),
    "lsf": Scheduler(
        title="LSF",
        commands={
            "bsub": "/usr/bin/bsub",
            "bkill": "/usr/bin/bkill",
            "bjobs": "/usr/bin/bjobs",
        },
        forbidden=frozenset(
            {
                "J",
                "q",
                "G",
                "o",
                "e",
                "oo",
                "eo",
                "cwd",
                "n",
                "W",
                "M",
                "E",
                "Ep",
                "I",
                "Ip",
                "Is",
                "L",
                "i",
                "env",
            }
        ),
        job_id="%J",
        executor=_lsf,
        tested=False,
    ),
    "sge": Scheduler(
        title="Grid Engine",
        commands={
            "qsub": "/usr/bin/qsub",
            "qdel": "/usr/bin/qdel",
            "qstat": "/usr/bin/qstat",
            "qacct": "/usr/bin/qacct",
        },
        forbidden=frozenset(
            {
                "N",
                "q",
                "A",
                "o",
                "e",
                "j",
                "wd",
                "cwd",
                "pe",
                "b",
                "S",
                "V",
                "v",
                "t",
                "u",
            }
        ),
        job_id="$JOB_ID",
        executor=_sge,
        tested=False,
    ),
    "flux": Scheduler(
        title="Flux",
        commands={"flux": "/usr/bin/flux"},
        forbidden=frozenset(
            {
                "job-name",
                "cores",
                "time-limit",
                "t",
                "cwd",
                "output",
                "error",
                "queue",
                "setattr",
                "cc",
                "bcc",
                "env",
                "env-remove",
                "env-file",
            }
        ),
        job_id="{{id}}",
        executor=_flux,
        tested=False,
    ),
}


def with_job_id(path: str, scheduler: Scheduler, what: str) -> str:
    """Return *path* with `JOB_ID` written as *scheduler* writes it.

    Raises
    ------
    ValueError
        If *path* has `JOB_ID` and *scheduler* can't put the id into a
        file name.

    Examples
    --------
    >>> with_job_id("logs/%j.out", SCHEDULERS["lsf"], "output")
    'logs/%J.out'
    """
    if JOB_ID not in path:
        return path
    if scheduler.job_id is None:
        raise ValueError(
            f"{what}: {scheduler.title} can't put the job's id ({JOB_ID}) into a "
            "file name; leave it out"
        )
    return path.replace(JOB_ID, scheduler.job_id)
