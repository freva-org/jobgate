"""The HTTP API (Litestar).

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

from litestar import Litestar, Request, Response, delete, get, post
from litestar.datastructures import State
from litestar.params import FromPath, JSONBody
from litestar.status_codes import HTTP_201_CREATED, HTTP_204_NO_CONTENT
from sqlalchemy.ext.asyncio import AsyncEngine

from . import __version__
from .callers import CALLER_HEADER, authenticate_caller
from .config import Settings
from .db import create_engine, migrate
from .errors import GatewayError
from .identity import SystemUser, check_system_user, lookup_system_user
from .oidc import Authenticator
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
    clock: Callable[[], datetime]
    system_users: Callable[[str], SystemUser | None]


# --- request and response bodies ---------------------------------------------


@dataclass
class TokenRequest:
    """Body of ``POST /api/v1/tokens``."""

    expires_at: datetime | None = None
    """When the token should expire; at most the gateway's maximum. The
    caller passes the expiry of its own token here."""

    label: str = ""
    """Free text for the user, e.g. which of their tokens this belongs to."""


@dataclass
class TokenInfo:
    """A gateway token, without its secret."""

    id: str
    user: str
    issuer: str
    caller: str
    label: str
    created_at: datetime
    expires_at: datetime

    @classmethod
    def of(cls, record: TokenRecord) -> TokenInfo:
        """Describe *record*."""
        return cls(
            id=record.id,
            user=record.username,
            issuer=record.issuer,
            caller=record.caller,
            label=record.label,
            created_at=record.created_at,
            expires_at=record.expires_at,
        )


@dataclass
class NewTokenInfo(TokenInfo):
    """A new gateway token: ``token`` is shown this once."""

    token: str = ""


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


# --- handlers ------------------------------------------------------------------


@get("/healthz", sync_to_thread=False)
def healthz() -> dict[str, str]:
    """Liveness: the process answers."""
    return {"status": "ok"}


@get("/.well-known/jobgate", sync_to_thread=False)
def well_known(request: Request[object, object, State]) -> dict[str, object]:
    """Tell callers the version, the mode and the trusted issuers."""
    settings = gateway(request).settings
    return {
        "version": __version__,
        "mode": settings.mode,
        "caller_header": CALLER_HEADER,
        "providers": [
            {"name": name, "issuer": p.expected_issuer, "audience": p.audience}
            for name, p in settings.providers.items()
        ],
    }


@post("/api/v1/tokens", status_code=HTTP_201_CREATED)
async def create_token(
    request: Request[object, object, State], data: JSONBody[TokenRequest]
) -> NewTokenInfo:
    """Make a gateway token for the user whose IdP token the caller sends."""
    gw = gateway(request)
    caller = caller_of(request, gw)
    identity = await gw.authenticator.identify(bearer(request), caller)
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
        token, identity, label=data.label[:200], created_at=now, expires_at=expires_at
    )
    info = TokenInfo.of(record)
    return NewTokenInfo(**info.__dict__, token=token.token)


@get("/api/v1/tokens")
async def list_tokens(request: Request[object, object, State]) -> list[TokenInfo]:
    """List the user's live tokens (through this caller), without secrets."""
    gw = gateway(request)
    owner = await token_owner(request)
    return [TokenInfo.of(r) for r in await gw.store.list(owner.identity, gw.clock())]


@delete("/api/v1/tokens/{token_id:str}", status_code=HTTP_204_NO_CONTENT)
async def revoke_token(
    request: Request[object, object, State], token_id: FromPath[str]
) -> None:
    """Revoke one of the user's tokens (the one presented, or another)."""
    gw = gateway(request)
    owner = await token_owner(request)
    if not await gw.store.revoke(token_id, owner.identity, gw.clock()):
        raise GatewayError(404, "No such token.")


def on_gateway_error(
    request: Request[object, object, State], exc: GatewayError
) -> Response[dict[str, str]]:
    """Answer a :class:`GatewayError` with its status and detail."""
    headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None
    return Response(
        {"detail": exc.detail}, status_code=exc.status_code, headers=headers
    )


def create_app(
    settings: Settings,
    *,
    engine: AsyncEngine | None = None,
    authenticator: Authenticator | None = None,
    clock: Callable[[], datetime] = utcnow,
    system_users: Callable[[str], SystemUser | None] = lookup_system_user,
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

    """
    db = engine or create_engine(settings.database_url)
    gw = Gateway(
        settings=settings,
        authenticator=authenticator or Authenticator(settings),
        store=TokenStore(db),
        clock=clock,
        system_users=system_users,
    )

    @asynccontextmanager
    async def lifespan(app: Litestar) -> AsyncIterator[None]:
        if settings.migrate_on_start:
            await migrate(db)
        try:
            yield
        finally:
            await db.dispose()

    return Litestar(
        route_handlers=[healthz, well_known, create_token, list_tokens, revoke_token],
        exception_handlers={GatewayError: on_gateway_error},
        state=State({"gateway": gw}),
        lifespan=[lifespan],
    )
