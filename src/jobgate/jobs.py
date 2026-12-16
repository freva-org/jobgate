"""Submitting, querying and cancelling jobs through reflow.

`command_for`, `resources_for` and `executor_for` are pure: they turn a
request and the settings into what reflow needs. `Jobs` does the I/O: it runs reflow's
blocking scheduler commands in worker threads (a few at a time), records
jobs in the `JobStore`, and refreshes their cached state by the rules of
`jobgate.jobstate`.
"""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import TypeVar

import anyio
import anyio.to_thread
from reflow.executors import ElementState, Executor, JobResources
from reflow.executors.util import ExecutorError, Runner

from .config import Settings
from .errors import GatewayError
from .identity import Identity, SystemUser, check_system_user
from .jobstate import apply, is_final, needs_refresh
from .jobstore import JobRecord, JobStore
from .models import JobRequest
from .schedulers import with_job_id

logger = logging.getLogger(__name__)

T = TypeVar("T")

#: Runs every job's program, with the environment the gateway decides.
ENV = "/usr/bin/env"


def _absolute(path: str, what: str) -> str:
    if not PurePosixPath(path).is_absolute():
        raise ValueError(f"{what}: give an absolute path")
    return path


def command_for(request: JobRequest, settings: Settings, caller: str) -> list[str]:
    """Return the command a job of *caller* runs for *request*.

    The program by its configured absolute path (never a path or name from
    the request's ``PATH``), started through ``env``, which leaves out
    ``job_unset_environment``, sets ``job_environment`` and the variables
    the request may set; everything else the job inherits stays, the
    scheduler's own variables among them. Without a shell, so the
    arguments are passed as they are.

    Raises
    ------
    ValueError
        What the caller may not do, to tell it.

    """
    rules = settings.callers[caller]
    program = settings.programs.get(request.program)
    if program is not None and request.program in rules.programs:
        prefix = program.args_prefix
        if request.args[: len(prefix)] != prefix:
            raise ValueError(
                f"args: {request.program} runs here only as "
                f"{' '.join([request.program, *prefix])} ..."
            )
        path = program.path
    elif rules.allow_any_command and PurePosixPath(request.program).is_absolute():
        path = request.program
    else:
        offered = ", ".join(rules.programs) or "none"
        raise ValueError(
            f"program: {request.program!r} is not one {caller} may run here "
            f"(may: {offered})"
        )
    refused = sorted(set(request.environment) - set(rules.environment))
    if refused:
        raise ValueError(
            f"environment: {caller} may not set {', '.join(refused)}"
            + (
                f" (may set: {', '.join(rules.environment)})"
                if rules.environment
                else ""
            )
        )
    command = [ENV]
    for name in settings.job_unset_environment:
        command += ["-u", name]
    variables = {**request.environment, **settings.job_environment}
    command += [f"{name}={value}" for name, value in variables.items()]
    return [*command, path, *request.args]


def resources_for(
    request: JobRequest, settings: Settings, *, home: str
) -> JobResources:
    """Return reflow's resources for *request*, under *settings*' rules.

    The request's format (patterns, ranges) is checked when it is decoded;
    these are the rules that depend on the gateway's settings.

    Raises
    ------
    ValueError
        What is wrong with the request, to tell the caller.

    """
    scheduler = settings.scheduler
    options: dict[str, str] = {}
    workdir = request.workdir or home
    if not workdir:
        raise ValueError("workdir: give one; the user has no home directory")
    workdir = _absolute(workdir, "workdir")
    offered = {scheduler.queue, *scheduler.queues} - {""}
    if request.queue and request.queue not in offered:
        choices = ", ".join(sorted(offered))
        raise ValueError(
            f"queue: {request.queue!r} isn't offered here"
            + (f"; choose from {choices}" if choices else "")
        )
    queue = request.queue or scheduler.queue
    if queue:
        options["queue"] = queue  # reflow writes it as Slurm's --partition
    if request.account and settings.mode == "single-user":
        raise ValueError("account: fixed by the gateway in single-user mode")
    account = request.account or scheduler.account
    if account:
        options["account"] = account
    allowed = {name.replace("_", "-") for name in scheduler.allowed_submit_options}
    for name, value in request.submit_options.items():
        if name.replace("_", "-") not in allowed:
            raise ValueError(f"submit_options: {name!r} is not allowed here")
        options[name] = value
    kind = scheduler.kind
    output = with_job_id(request.output, kind, "output") if request.output else None
    error = with_job_id(request.error, kind, "error") if request.error else None
    return JobResources(
        job_name=request.name,
        cpus=request.cpus,
        time_limit=request.time,
        mem=request.mem,
        output_path=Path(output) if output else None,
        error_path=Path(error) if error else None,
        submit_options=options,
        workdir=Path(workdir),
    )


def executor_for(
    settings: Settings, user: str, *, runner: Runner | None = None
) -> Executor:
    """Return the executor that submits *user*'s jobs.

    In single-user mode every job runs as the gateway's own account; in
    multi-user mode as *user*, through ``sudo -n -u <user> --``.
    """
    scheduler = settings.scheduler
    executor = scheduler.kind.executor(scheduler.command_paths(), runner)
    if settings.mode == "multi-user":
        sudo = settings.multi_user.sudo
        return executor.with_prefix([sudo, "-n", "-u", user, "--"])
    return executor


def _scheduler_failed(exc: ExecutorError | OSError) -> GatewayError:
    if isinstance(exc, OSError):
        return GatewayError(502, f"The scheduler command failed to start: {exc}")
    lines = [ln for ln in exc.result.stderr.strip().splitlines() if ln.strip()]
    said = lines[-1][:300] if lines else f"exit {exc.result.returncode}"
    return GatewayError(502, f"The scheduler refused: {said}")


class Jobs:
    """Jobs of users, through reflow, recorded in a `JobStore`."""

    def __init__(
        self,
        settings: Settings,
        store: JobStore,
        *,
        clock: Callable[[], datetime],
        system_users: Callable[[str], SystemUser | None],
        home: str,
        runner: Runner | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.clock = clock
        self.system_users = system_users
        self.home = home
        """The gateway account's home: single-user jobs run there."""
        self.runner = runner
        self._limiter = anyio.CapacityLimiter(settings.scheduler.max_parallel_queries)

    def _executor(self, user: str) -> Executor:
        return executor_for(self.settings, user, runner=self.runner)

    async def _in_thread(self, call: Callable[[], T]) -> T:
        return await anyio.to_thread.run_sync(call, limiter=self._limiter)

    def _home_of(self, identity: Identity) -> str:
        if self.settings.mode == "single-user":
            return self.home
        user = self.system_users(identity.user)
        check_system_user(user, self.settings.multi_user)
        return user.home if user is not None else ""

    async def submit(self, identity: Identity, request: JobRequest) -> JobRecord:
        """Submit *request* for *identity*; record and return the job.

        Raises
        ------
        GatewayError
            400 for a bad request; 403 for a program, argument or variable
            the caller may not use, or a user jobgate may not act for; 502
            when the scheduler refuses or can't be reached.

        """
        try:
            command = command_for(request, self.settings, identity.caller)
        except ValueError as exc:
            raise GatewayError(403, str(exc)) from exc
        home = self._home_of(identity)
        try:
            resources = resources_for(request, self.settings, home=home)
        except ValueError as exc:
            raise GatewayError(400, str(exc)) from exc
        executor = self._executor(identity.user)
        try:
            scheduler_job_id = await self._in_thread(
                lambda: executor.submit(resources, command)
            )
        except (ExecutorError, OSError) as exc:
            raise _scheduler_failed(exc) from exc
        record = await self.store.add(
            identity,
            scheduler=self.settings.scheduler.type,
            scheduler_job_id=scheduler_job_id,
            job_name=request.name,
            now=self.clock(),
        )
        logger.info(
            "submitted job %s (%s %s) for %s through %s",
            record.id,
            record.scheduler,
            scheduler_job_id,
            identity.user,
            identity.caller,
        )
        return record

    async def _refresh(self, record: JobRecord, *, force: bool = False) -> JobRecord:
        policy = self.settings.refresh_policy
        if not force and not needs_refresh(record.state, policy, self.clock()):
            return record
        executor = self._executor(record.identity.user)
        observed: ElementState = await self._in_thread(
            lambda: executor.job_states(record.scheduler_job_id).overall()
        )
        state = apply(record.state, observed, self.clock())
        await self.store.save_state(record.id, state)
        return dataclasses.replace(record, state=state)

    async def _owned(self, identity: Identity, job_id: str) -> JobRecord:
        record = await self.store.get(job_id, identity)
        if record is None:
            raise GatewayError(404, "No such job.")
        return record

    async def get(self, identity: Identity, job_id: str) -> JobRecord:
        """Return *identity*'s job *job_id*, its state refreshed if stale."""
        return await self._refresh(await self._owned(identity, job_id))

    async def list(self, identity: Identity, *, limit: int = 100) -> list[JobRecord]:
        """Return *identity*'s jobs, newest first, stale states refreshed."""
        records = await self.store.list(identity, limit=limit)
        fresh: list[JobRecord] = list(records)

        async def refresh(index: int) -> None:
            fresh[index] = await self._refresh(records[index])

        async with anyio.create_task_group() as group:
            for index in range(len(records)):
                group.start_soon(refresh, index)
        return fresh

    async def cancel(self, identity: Identity, job_id: str) -> JobRecord:
        """Cancel *identity*'s job *job_id*; return its state afterwards.

        Cancelling a job that has ended is fine: nothing happens.
        """
        record = await self._owned(identity, job_id)
        if is_final(record.state, self.settings.refresh_policy, self.clock()):
            return record
        executor = self._executor(identity.user)
        try:
            await self._in_thread(lambda: executor.cancel(record.scheduler_job_id))
        except (ExecutorError, OSError) as exc:
            raise _scheduler_failed(exc) from exc
        logger.info("cancelled job %s for %s", record.id, identity.user)
        return await self._refresh(record, force=True)
