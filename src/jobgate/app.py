"""The HTTP API (Litestar). Its docs are served at ``/api/docs``.

Every ``/api`` request carries two credentials:

- the caller's server token, in the ``Jobgate-Caller-Token`` header: which
  service is asking;
- ``Authorization: Bearer ...``: the user. To create a gateway token, a
  user token of an identity provider; otherwise a gateway token.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

import msgspec
from litestar import Litestar, Request, Response, delete, get, post
from litestar.datastructures import State
from litestar.openapi.datastructures import ResponseSpec
from litestar.params import JSONBody, Parameter
from litestar.serialization import encode_json
from litestar.status_codes import (
    HTTP_201_CREATED,
    HTTP_202_ACCEPTED,
    HTTP_204_NO_CONTENT,
    HTTP_302_FOUND,
)
from reflow.executors.util import Runner
from sqlalchemy.ext.asyncio import AsyncEngine

from . import __version__
from .audit import AuditLog, event_for
from .callers import CALLER_HEADER, authenticate_caller
from .config import Settings, settings_of
from .db import create_engine, migrate
from .errors import GatewayError
from .identity import Identity, SystemUser, check_system_user, lookup_system_user
from .jobs import Jobs
from .jobstate import is_final, outcome
from .jobstore import JobRecord, JobStore
from .models import (
    ErrorBody,
    JobInfo,
    JobRequest,
    NewTokenInfo,
    ProviderInfo,
    SchedulerInfo,
    ServiceInfo,
    TokenInfo,
    TokenRequest,
)
from .oidc import Authenticator
from .openapi import WITH_GATEWAY_TOKEN, WITH_USER_TOKEN, base_url, openapi_config
from .store import TokenRecord, TokenStore
from .tokens import expiry, new_token


def utcnow() -> datetime:
    """Return the current time, time-zone aware."""
    return datetime.now(UTC)


@dataclass
class Gateway:
    """What the handlers need; kept on the app's state."""

    settings: Settings
    authenticator: Authenticator
    store: TokenStore
    jobs: Jobs
    audit: AuditLog
    clock: Callable[[], datetime]
    system_users: Callable[[str], SystemUser | None]


# --- answers ----------------------------------------------------------------------


def token_info(record: TokenRecord) -> TokenInfo:
    """Describe the token *record*."""
    return TokenInfo(
        id=record.id,
        user=record.username,
        issuer=record.issuer,
        caller=record.caller,
        label=record.label,
        created_at=record.created_at,
        expires_at=record.expires_at,
    )


def job_info(record: JobRecord, gw: Gateway) -> JobInfo:
    """Describe the job *record*."""
    state = record.state
    return JobInfo(
        id=record.id,
        scheduler=record.scheduler,
        scheduler_job_id=record.scheduler_job_id,
        user=record.identity.user,
        caller=record.identity.caller,
        name=record.job_name,
        submitted_at=record.submitted_at,
        status=state.status.value,
        reason=state.reason,
        outcome=outcome(state),
        updated_at=state.updated_at,
        ended_at=state.ended_at,
        final=is_final(state, gw.settings.refresh_policy, gw.clock()),
    )


def _errors(*codes: int) -> dict[int, ResponseSpec]:
    """Document the error answers *codes* of a handler."""
    meaning = {
        400: "The request doesn't fit the schema or the gateway's rules.",
        401: "A credential is missing or not valid.",
        403: "The user may not use the gateway, or not for this.",
        404: "No such job or token, or not the user's.",
        409: "The user holds too many gateway tokens.",
        502: "The scheduler refused or couldn't be reached; ``detail`` says why.",
    }
    return {
        # Not generate_examples: Litestar would invent random ones; ErrorBody
        # has its own.
        code: ResponseSpec(
            data_container=ErrorBody,
            description=meaning[code],
            generate_examples=False,
        )
        for code in codes
    }


# --- helpers -------------------------------------------------------------------


def bearer(request: Request[object, object, State]) -> str:
    """Return the bearer token of *request*.

    Raises
    ------
    GatewayError
        401 without one.

    """
    scheme, _, credentials = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not credentials.strip():
        raise GatewayError(401, "Missing Bearer token.")
    return credentials.strip()


def gateway(request: Request[object, object, State]) -> Gateway:
    """Return the app's :class:`Gateway`."""
    found: Gateway = request.app.state.gateway
    return found


def caller_of(request: Request[object, object, State], gw: Gateway) -> str:
    """Authenticate the caller of *request*."""
    return authenticate_caller(request.headers.get(CALLER_HEADER), gw.settings.callers)


async def token_owner(request: Request[object, object, State]) -> TokenRecord:
    """Authenticate caller and gateway token; return the token's record."""
    gw = gateway(request)
    caller = caller_of(request, gw)
    return await gw.store.authenticate(bearer(request), caller, gw.clock())


async def audit(
    request: Request[object, object, State],
    action: str,
    *,
    error: GatewayError | None = None,
    identity: Identity | None = None,
    caller: str | None = None,
    detail: dict[str, Any] | None = None,
    **fields: str | None,
) -> None:
    """Write *action* to the audit log: done, or refused with *error*.

    Only once the caller is known: a request without a valid caller token
    is turned away before anything is looked at, and not written down
    (scanners would fill the table).
    """
    gw = gateway(request)
    entry = dict(detail or {})
    outcome: Literal["ok", "refused", "failed"] = "ok"
    if error is not None:
        outcome = "failed" if error.status_code >= 500 else "refused"
        entry.update(status=error.status_code, reason=error.detail)
    client = request.client.host if request.client else None
    await gw.audit.record(
        event_for(
            action,
            outcome,
            gw.clock(),
            identity=identity,
            caller=caller,
            client=client,
            detail=entry,
            **fields,
        )
    )


def job_detail(data: JobRequest) -> dict[str, Any]:
    """Return what the audit log keeps of *data*: no environment values."""
    return {
        "program": data.program,
        "args": data.args,
        "environment": sorted(data.environment),
        "name": data.name,
        "queue": data.queue,
        "account": data.account,
        "workdir": data.workdir,
    }


# --- handlers ------------------------------------------------------------------


@get("/", sync_to_thread=False, include_in_schema=False)
def root(request: Request[object, object, State]) -> Response[None]:
    """Send visitors of ``/`` to the API docs (or say there are none).

    The ``Location`` is relative, so the redirect works behind a proxy that
    strips a path prefix.
    """
    if not gateway(request).settings.openapi:
        raise GatewayError(404, "No API docs here; the API is under /api/v1.")
    return Response(None, status_code=HTTP_302_FOUND, headers={"Location": "api/docs"})


@get("/healthz", sync_to_thread=False, tags=["Service"], summary="Liveness")
def healthz() -> dict[str, str]:
    """Answer ``{"status": "ok"}`` while the process runs."""
    return {"status": "ok"}


@get(
    "/.well-known/jobgate",
    sync_to_thread=False,
    tags=["Service"],
    summary="What this gateway offers",
)
def well_known(request: Request[object, object, State]) -> ServiceInfo:
    """Describe the gateway.

    The version, the mode, the trusted identity providers, and what a job
    request may choose: queues, scheduler options, and whether the
    account is the caller's choice.
    """
    settings = gateway(request).settings
    scheduler = settings.scheduler
    offered = {scheduler.queue, *scheduler.queues} - {""}
    return ServiceInfo(
        version=__version__,
        url=base_url(request, settings.public_url),
        mode=settings.mode,
        caller_header=CALLER_HEADER,
        providers=[
            ProviderInfo(name=name, issuer=p.expected_issuer, audience=p.audience)
            for name, p in settings.providers.items()
        ],
        scheduler=SchedulerInfo(
            type=scheduler.type,
            default_queue=scheduler.queue or None,
            queues=sorted(offered),
            submit_options=list(scheduler.allowed_submit_options),
            account="choosable" if settings.mode == "multi-user" else "fixed",
        ),
    )


@post(
    "/api/v1/tokens",
    status_code=HTTP_201_CREATED,
    tags=["Tokens"],
    summary="Make a gateway token",
    security=WITH_USER_TOKEN,
    responses=_errors(400, 401, 403, 409),
)
async def create_token(
    request: Request[object, object, State], data: JSONBody[TokenRequest]
) -> NewTokenInfo:
    """Make a gateway token for the user whose access token is sent.

    The first step for every user session: the jobs requests need it. Its
    secret is in the answer only this once.
    """
    gw = gateway(request)
    caller = caller_of(request, gw)
    identity: Identity | None = None
    detail = {"label": data.label}
    try:
        identity = await gw.authenticator.identify(bearer(request), caller)
        info, token = await _make_token(gw, identity, data)
    except GatewayError as exc:
        await audit(
            request,
            "token.create",
            error=exc,
            identity=identity,
            caller=caller,
            detail=detail,
        )
        raise
    detail["expires_at"] = info.expires_at.isoformat()
    await audit(
        request, "token.create", identity=identity, token_id=info.id, detail=detail
    )
    return NewTokenInfo(**msgspec.structs.asdict(info), token=token)


async def _make_token(
    gw: Gateway, identity: Identity, data: TokenRequest
) -> tuple[TokenInfo, str]:
    """Make a gateway token for *identity*: its description and secret."""
    caller = identity.caller
    if gw.settings.mode == "multi-user":
        check_system_user(gw.system_users(identity.user), gw.settings.multi_user)
    now = gw.clock()
    if data.expires_at is not None and data.expires_at.tzinfo is None:
        raise GatewayError(400, "expires_at needs a time zone, e.g. ...Z")
    try:
        expires_at = expiry(
            data.expires_at,
            now=now,
            max_lifetime=timedelta(days=gw.settings.token_max_lifetime_days),
        )
    except ValueError as exc:
        raise GatewayError(400, str(exc)) from exc
    limit = gw.settings.callers[caller].max_tokens_per_user
    if await gw.store.count_live(identity, now) >= limit:
        raise GatewayError(
            409,
            f"User {identity.user!r} already holds {limit} tokens through "
            f"{caller!r}; revoke one first.",
        )
    token = new_token()
    record = await gw.store.add(
        token, identity, label=data.label, created_at=now, expires_at=expires_at
    )
    return token_info(record), token.token


@get(
    "/api/v1/tokens",
    tags=["Tokens"],
    summary="List the user's gateway tokens",
    security=WITH_GATEWAY_TOKEN,
    responses=_errors(401),
)
async def list_tokens(request: Request[object, object, State]) -> list[TokenInfo]:
    """List the user's live gateway tokens through this caller.

    Without their secrets.
    """
    gw = gateway(request)
    owner = await token_owner(request)
    return [token_info(r) for r in await gw.store.list(owner.identity, gw.clock())]


@delete(
    "/api/v1/tokens/{token_id:str}",
    status_code=HTTP_204_NO_CONTENT,
    tags=["Tokens"],
    summary="Revoke a gateway token",
    security=WITH_GATEWAY_TOKEN,
    responses=_errors(401, 404),
)
async def revoke_token(
    request: Request[object, object, State],
    token_id: Annotated[str, Parameter(description="The token's ``id``.")],
) -> None:
    """Revoke one of the user's gateway tokens.

    The one presented (to log out), or another.
    """
    gw = gateway(request)
    caller = caller_of(request, gw)
    identity: Identity | None = None
    try:
        identity = (
            await gw.store.authenticate(bearer(request), caller, gw.clock())
        ).identity
        if not await gw.store.revoke(token_id, identity, gw.clock()):
            raise GatewayError(404, "No such token.")
    except GatewayError as exc:
        await audit(
            request,
            "token.revoke",
            error=exc,
            identity=identity,
            caller=caller,
            token_id=token_id,
        )
        raise
    await audit(request, "token.revoke", identity=identity, token_id=token_id)


@post(
    "/api/v1/jobs",
    status_code=HTTP_201_CREATED,
    tags=["Jobs"],
    summary="Submit a job",
    security=WITH_GATEWAY_TOKEN,
    responses=_errors(400, 401, 403, 502),
)
async def submit_job(
    request: Request[object, object, State], data: JSONBody[JobRequest]
) -> JobInfo:
    """Submit a job for the user of the gateway token.

    Only ``program`` is required; everything else has a default. The answer
    is the job, with jobgate's ``id`` to follow it by.
    """
    gw = gateway(request)
    caller = caller_of(request, gw)
    identity: Identity | None = None
    detail = job_detail(data)
    try:
        identity = (
            await gw.store.authenticate(bearer(request), caller, gw.clock())
        ).identity
        record = await gw.jobs.submit(identity, data)
    except GatewayError as exc:
        await audit(
            request,
            "job.submit",
            error=exc,
            identity=identity,
            caller=caller,
            detail=detail,
        )
        raise
    await audit(
        request,
        "job.submit",
        identity=identity,
        job_id=record.id,
        scheduler_job_id=record.scheduler_job_id,
        detail=detail,
    )
    return job_info(record, gw)


@get(
    "/api/v1/jobs",
    tags=["Jobs"],
    summary="List the user's jobs",
    security=WITH_GATEWAY_TOKEN,
    responses=_errors(401),
)
async def list_jobs(
    request: Request[object, object, State],
    limit: Annotated[
        int, Parameter(ge=1, le=1000, description="At most this many jobs.")
    ] = 100,
) -> list[JobInfo]:
    """List the user's jobs submitted through this caller, newest first.

    States are refreshed where stale.
    """
    gw = gateway(request)
    owner = await token_owner(request)
    return [job_info(r, gw) for r in await gw.jobs.list(owner.identity, limit=limit)]


@get(
    "/api/v1/jobs/{job_id:str}",
    tags=["Jobs"],
    summary="Get a job's state",
    security=WITH_GATEWAY_TOKEN,
    responses=_errors(401, 404),
)
async def get_job(
    request: Request[object, object, State],
    job_id: Annotated[str, Parameter(description="jobgate's ``id`` of the job.")],
) -> JobInfo:
    """Return one of the user's jobs.

    Poll this until ``final`` is true: jobgate asks the scheduler at most
    every few seconds and answers from its database in between.
    """
    gw = gateway(request)
    owner = await token_owner(request)
    return job_info(await gw.jobs.get(owner.identity, job_id), gw)


@delete(
    "/api/v1/jobs/{job_id:str}",
    status_code=HTTP_202_ACCEPTED,
    tags=["Jobs"],
    summary="Cancel a job",
    security=WITH_GATEWAY_TOKEN,
    responses=_errors(401, 404, 502),
)
async def cancel_job(
    request: Request[object, object, State],
    job_id: Annotated[str, Parameter(description="jobgate's ``id`` of the job.")],
) -> JobInfo:
    """Cancel one of the user's jobs.

    The answer is its state right after; the scheduler may take a moment to
    end it. Cancelling a job that has ended does nothing.
    """
    gw = gateway(request)
    caller = caller_of(request, gw)
    identity: Identity | None = None
    try:
        identity = (
            await gw.store.authenticate(bearer(request), caller, gw.clock())
        ).identity
        record = await gw.jobs.cancel(identity, job_id)
    except GatewayError as exc:
        await audit(
            request,
            "job.cancel",
            error=exc,
            identity=identity,
            caller=caller,
            job_id=job_id,
        )
        raise
    await audit(
        request,
        "job.cancel",
        identity=identity,
        job_id=record.id,
        scheduler_job_id=record.scheduler_job_id,
    )
    return job_info(record, gw)


def on_gateway_error(
    request: Request[object, object, State], exc: GatewayError
) -> Response[dict[str, object]]:
    """Answer a :class:`GatewayError` with its status and detail."""
    headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
    return Response(
        {"status_code": exc.status_code, "detail": exc.detail},
        status_code=exc.status_code,
        headers=headers,
    )


def create_app(
    settings: Settings,
    *,
    engine: AsyncEngine | None = None,
    authenticator: Authenticator | None = None,
    clock: Callable[[], datetime] = utcnow,
    system_users: Callable[[str], SystemUser | None] = lookup_system_user,
    runner: Runner | None = None,
    home: str | None = None,
) -> Litestar:
    """Return the jobgate app.

    Parameters
    ----------
    settings : Settings
        The configuration.
    engine : AsyncEngine | None
        The database; ``None``: one for ``settings.database_url``.
    authenticator : Authenticator | None
        Turns IdP tokens into identities; ``None``: from the settings.
    clock : Callable[[], datetime]
        The current time (tests move it).
    system_users : Callable[[str], SystemUser | None]
        Looks system users up (tests fake it).
    runner : Runner | None
        Runs scheduler commands; ``None``: reflow's (tests fake it).
    home : str | None
        Where single-user jobs run by default; ``None``: the gateway
        account's home.

    """
    db = engine or create_engine(settings.database_url)
    gw = Gateway(
        settings=settings,
        authenticator=authenticator or Authenticator(settings),
        store=TokenStore(db),
        jobs=Jobs(
            settings,
            JobStore(db),
            clock=clock,
            system_users=system_users,
            home=str(Path.home()) if home is None else home,
            runner=runner,
        ),
        audit=AuditLog(db, retention_days=settings.audit_retention_days),
        clock=clock,
        system_users=system_users,
    )

    @asynccontextmanager
    async def lifespan(app: Litestar) -> AsyncIterator[None]:
        if settings.migrate_on_start:
            await migrate(db)
        await gw.audit.purge(clock())
        try:
            yield
        finally:
            await db.dispose()

    return Litestar(
        route_handlers=[
            root,
            healthz,
            well_known,
            create_token,
            list_tokens,
            revoke_token,
            submit_job,
            list_jobs,
            get_job,
            cancel_job,
        ],
        exception_handlers={GatewayError: on_gateway_error},
        openapi_config=(
            openapi_config(__version__, settings.public_url)
            if settings.openapi
            else None
        ),
        state=State({"gateway": gw}),
        lifespan=[lifespan],
    )


def openapi_document() -> dict[str, Any]:
    """Return jobgate's OpenAPI schema, as served at ``/api/docs``.

    It depends on the code only: not on the settings, nor on the environment
    it runs in (the dev containers set provider settings, say).
    """
    app = create_app(
        settings_of(openapi=True), engine=create_engine("sqlite+aiosqlite://")
    )
    # Litestar's encoder, as for /api/docs/openapi.json: examples are structs.
    document: dict[str, Any] = msgspec.json.decode(
        encode_json(app.openapi_schema.to_schema())
    )
    return document
