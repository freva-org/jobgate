"""Request and response bodies of the HTTP API.

msgspec structs: their constraints (ranges, patterns, lengths) are checked
before a handler runs, and together with the descriptions and examples
they make up the OpenAPI schema at ``/api/docs``. The job request uses
the same words on every scheduler: ``cpus``, ``mem``, ``time``, ``queue``,
``account``, ``workdir``; anything scheduler-specific goes into
``submit_options``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from msgspec import Meta, Struct

# --- errors -----------------------------------------------------------------------


class ErrorBody(Struct, kw_only=True):
    """What every error answer carries."""

    status_code: Annotated[int, Meta(description="The HTTP status, again.")]
    detail: Annotated[
        str,
        Meta(
            description="What went wrong, for a person to read.",
            examples=["mem: a number with an optional unit K, M, G or T"],
        ),
    ]
    extra: Annotated[
        list[dict[str, str]] | None,
        Meta(
            description="For a request that doesn't fit the schema: which "
            "field, and why."
        ),
    ] = None


# --- tokens -----------------------------------------------------------------------


class TokenRequest(Struct, kw_only=True, forbid_unknown_fields=True):
    """Body of ``POST /api/v1/tokens``."""

    expires_at: Annotated[
        datetime | None,
        Meta(
            description="When the token should expire, with a time zone; at "
            "most the gateway's maximum. Pass the expiry of the user token you "
            "send, so both end together. Default: the maximum.",
            examples=["2027-01-31T12:00:00Z"],
        ),
    ] = None
    label: Annotated[
        str,
        Meta(
            max_length=200,
            description="Free text for the user, e.g. which session it belongs to.",
            examples=["freva web session"],
        ),
    ] = ""


class TokenInfo(Struct, kw_only=True):
    """A gateway token, without its secret."""

    id: Annotated[str, Meta(description="The token's id, e.g. to revoke it.")]
    user: Annotated[str, Meta(description="The user it stands for.")]
    issuer: Annotated[str, Meta(description="The identity provider of the user.")]
    caller: Annotated[str, Meta(description="The service it was made for.")]
    label: str
    created_at: datetime
    expires_at: datetime


class NewTokenInfo(TokenInfo, kw_only=True):
    """A new gateway token; ``token`` is shown this once."""

    token: Annotated[
        str,
        Meta(
            description="The token: send it as ``Authorization: Bearer ...`` "
            "with every jobs request. Keep it secret; it can't be shown again.",
            examples=["jg_3f9a1c2b7d4e8f60_Qm9vZ2xlIGlzIG5vdCBhIHNlY3JldA"],
        ),
    ]


# --- jobs -------------------------------------------------------------------------

_ARGUMENT = Annotated[str, Meta(min_length=1, pattern=r"^[^\x00]*$")]
_PATH = Annotated[str, Meta(min_length=1, max_length=4096, pattern=r"^[^\x00\n]*$")]
_NAME = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
_SCHEDULER_WORD = Annotated[str, Meta(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")]


_ENV_NAME = Annotated[str, Meta(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", max_length=128)]
_ENV_VALUE = Annotated[str, Meta(max_length=8192, pattern=r"^[^\x00]*$")]


class JobRequest(Struct, kw_only=True, forbid_unknown_fields=True):
    """Body of ``POST /api/v1/jobs``: what to run, and with what.

    Only ``program`` is required. Resources use reflow's words, which mean
    the same on every scheduler.
    """

    program: Annotated[
        str,
        Meta(
            min_length=1,
            max_length=4096,
            pattern=r"^[^\x00\n]*$",
            description="The program to run, by its name in the gateway's "
            "configuration, from those this caller may run (by default only "
            "``freva-client``). The gateway runs it by its configured absolute "
            "path, never by one in the request.",
            examples=["freva-client"],
        ),
    ]
    args: Annotated[
        list[_ARGUMENT],
        Meta(
            max_length=1024,
            description="The program's arguments. Passed as given, without a "
            "shell: no pipes, redirections or variables. The gateway may "
            "require them to start a certain way (e.g. ``plugin``).",
            examples=[["plugin", "run", "pca", "--year", "2020"]],
        ),
    ] = []
    environment: Annotated[
        dict[_ENV_NAME, _ENV_VALUE],
        Meta(
            max_length=64,
            description="Variables to set for the job, from those the gateway "
            "lets this caller set (e.g. a token the job reports with). Never "
            "``PATH`` or anything else that decides what runs. The value ends "
            "up in the scheduler's record of the job: use short-lived, "
            "narrow tokens.",
            examples=[{"FREVA_RUN_TOKEN": "frt_..."}],
        ),
    ] = {}
    name: Annotated[
        str,
        Meta(
            pattern=_NAME,
            description="The job's name in the scheduler: letters, digits, "
            "``.``, ``_`` and ``-``, at most 64.",
            examples=["freva-plugin"],
        ),
    ] = "jobgate"
    cpus: Annotated[
        int, Meta(ge=1, le=4096, description="CPUs for the job.", examples=[4])
    ] = 1
    mem: Annotated[
        str,
        Meta(
            pattern=r"^[1-9][0-9]{0,6}[KMGT]?$",
            description="Memory: a number with an optional unit K, M, G or T "
            "(none: megabytes).",
            examples=["4G", "500M"],
        ),
    ] = "1G"
    time: Annotated[
        str,
        Meta(
            pattern=r"^([0-9]{1,3}-)?[0-9]{1,4}(:[0-5]?[0-9]){0,2}$",
            description="Wall-clock limit: minutes, ``HH:MM:SS``, or "
            "``days-HH:MM:SS``.",
            examples=["30", "02:00:00", "1-12:00:00"],
        ),
    ] = "00:30:00"
    queue: Annotated[
        _SCHEDULER_WORD | None,
        Meta(
            description="Where the job runs: one of the gateway's queues (on "
            "Slurm: partitions; ``GET /.well-known/jobgate`` lists them). "
            "Default: the gateway's default queue.",
            examples=["compute", "shared"],
        ),
    ] = None
    account: Annotated[
        _SCHEDULER_WORD | None,
        Meta(
            description="The project to charge. Multi-user mode only; the "
            "scheduler checks that the user may use it. Default: the gateway's "
            "account, or the user's default one.",
            examples=["ab1234"],
        ),
    ] = None
    workdir: Annotated[
        _PATH | None,
        Meta(
            description="Absolute directory the job runs in. Default: the user's home.",
            examples=["/work/ab1234/run-01"],
        ),
    ] = None
    output: Annotated[
        _PATH | None,
        Meta(
            description="File for stdout, absolute or relative to ``workdir``. "
            "``%j`` stands for the job's id, on every scheduler but PBS, "
            "where it is refused. Default: the scheduler's (on Slurm "
            "``slurm-%j.out`` in ``workdir``). jobgate never reads it.",
            examples=["logs/%j.out"],
        ),
    ] = None
    error: Annotated[
        _PATH | None,
        Meta(
            description="File for stderr, like ``output``. Default: with stdout.",
            examples=["logs/%j.err"],
        ),
    ] = None
    submit_options: Annotated[
        dict[
            Annotated[str, Meta(pattern=r"^[A-Za-z][A-Za-z0-9_-]*$")],
            Annotated[str, Meta(pattern=r"^[^\x00\n]*$")],
        ],
        Meta(
            description="Scheduler-specific options, by name without dashes, "
            "as the scheduler spells them, from those the gateway allows "
            "(``GET /.well-known/jobgate`` lists them).",
            examples=[{"qos": "express", "constraint": "512G"}],
        ),
    ] = {}


JobStatusName = Literal["QUEUED", "RUNNING", "ENDED", "UNKNOWN"]
OutcomeName = Literal["completed", "failed", "cancelled", "timeout", "out_of_memory"]


class JobInfo(Struct, kw_only=True):
    """A job, and its state as the gateway last learned it."""

    id: Annotated[
        str,
        Meta(
            description="jobgate's id of the job: use it in ``/api/v1/jobs/{id}``.",
            examples=["5d1e0c9a3b7f2e41"],
        ),
    ]
    scheduler: Annotated[str, Meta(examples=["slurm"])]
    scheduler_job_id: Annotated[
        str, Meta(description="The scheduler's id of the job.", examples=["4711"])
    ]
    user: Annotated[str, Meta(description="Whose job it is.", examples=["jane"])]
    caller: Annotated[str, Meta(description="The service it was submitted through.")]
    name: str
    submitted_at: datetime
    status: Annotated[
        JobStatusName,
        Meta(
            description="``QUEUED`` (waiting), ``RUNNING``, ``ENDED`` "
            "(whatever the outcome: see ``reason``), or ``UNKNOWN`` (the "
            "scheduler couldn't be asked; the last known state is kept)."
        ),
    ]
    reason: Annotated[
        str,
        Meta(
            description="The scheduler's own word: ``SUBMITTED``, ``PENDING``, "
            "``RUNNING``, ``COMPLETED``, ``FAILED``, ``CANCELLED``, "
            "``TIMEOUT``, ``OUT_OF_MEMORY``, ... Empty for a job that ended "
            "before the scheduler said why; it follows shortly.",
            examples=["COMPLETED"],
        ),
    ]
    outcome: Annotated[
        OutcomeName | None,
        Meta(
            description="How an ended job ended, the same words on every "
            "scheduler: ``completed``, ``failed``, ``cancelled``, ``timeout`` "
            "or ``out_of_memory``. Null while it hasn't ended, or before the "
            "scheduler said how.",
            examples=["completed"],
        ),
    ] = None
    updated_at: Annotated[
        datetime,
        Meta(description="When the scheduler last confirmed this state."),
    ]
    ended_at: Annotated[
        datetime | None, Meta(description="When the job was first seen ended.")
    ]
    final: Annotated[
        bool,
        Meta(description="Whether the state can't change any more: stop polling."),
    ]


# --- the service -------------------------------------------------------------------


class ProviderInfo(Struct, kw_only=True):
    """An identity provider whose users the gateway serves."""

    name: str
    issuer: Annotated[str, Meta(description="The ``iss`` of its tokens.")]
    audience: Annotated[str, Meta(description="The audience its tokens must be for.")]


class SchedulerInfo(Struct, kw_only=True):
    """What a job request may choose on this gateway."""

    type: Annotated[
        str,
        Meta(
            description="``slurm``, ``pbs``, ``lsf``, ``sge`` or ``flux``.",
            examples=["slurm"],
        ),
    ]
    default_queue: Annotated[
        str | None,
        Meta(
            description="Where jobs go without a ``queue``; null: the "
            "scheduler's default."
        ),
    ]
    queues: Annotated[list[str], Meta(description="Queues a request may name.")]
    submit_options: Annotated[
        list[str],
        Meta(description="Names a request may use in ``submit_options``."),
    ]
    account: Annotated[
        Literal["fixed", "choosable"],
        Meta(
            description="``choosable``: a request may name the ``account`` "
            "(multi-user mode); ``fixed``: the gateway decides."
        ),
    ]


class ServiceInfo(Struct, kw_only=True):
    """Body of ``GET /.well-known/jobgate``."""

    version: str
    url: Annotated[
        str,
        Meta(
            description="The address the gateway is reached at: its "
            "``public_url``, or the address this request came to.",
            examples=["https://jobgate.example.org"],
        ),
    ]
    mode: Annotated[
        Literal["single-user", "multi-user"],
        Meta(
            description="``single-user``: jobs run as the gateway's account; "
            "``multi-user``: as the user."
        ),
    ]
    caller_header: Annotated[str, Meta(description="The header for the caller token.")]
    providers: list[ProviderInfo]
    scheduler: SchedulerInfo
