"""A fake identity provider, settings and a test app."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from litestar.testing import TestClient
from py_oidc_auth import OIDCAuth
from reflow.executors.util import CommandResult, ExecutorError

from jobgate.app import create_app
from jobgate.audit import AuditEvent
from jobgate.config import Settings
from jobgate.db import create_engine
from jobgate.identity import SystemUser, lookup_system_user
from jobgate.oidc import Authenticator
from jobgate.tokens import sha256

FREVA_TOKEN = "jgc_freva-test-token"
CLAW_TOKEN = "jgc_claw-test-token"


class Issuer:
    """A fake identity provider: a key pair and an issuer URL."""

    def __init__(self, name: str) -> None:
        self.url = f"https://{name}.example.org/realms/main"
        self.kid = f"{name}-key"
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwk(self) -> dict[str, Any]:
        jwk: dict[str, Any] = json.loads(
            pyjwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key())
        )
        return {**jwk, "kid": self.kid, "alg": "RS256", "use": "sig"}

    def token(self, signer: Issuer | None = None, **claims: Any) -> str:
        signer = signer or self
        payload = {
            "iss": self.url,
            "sub": "sub-jane",
            "preferred_username": "jane",
            "aud": "jobgate",
            "azp": "freva",
            "exp": int(time.time()) + 300,
            "iat": int(time.time()),
            **claims,
        }
        return pyjwt.encode(
            payload, signer.key, algorithm="RS256", headers={"kid": signer.kid}
        )


def jobgate_variables(environ: dict[str, str] | os._Environ[str]) -> list[str]:
    """The variables in *environ* that jobgate's settings would read.

    Those named ``JOBGATE_`` (in any case, as pydantic-settings matches
    them) and ``CREDENTIALS_DIRECTORY``. ``JOBGATE_TEST_*`` only switch
    test modules on, at import, and are left alone.
    """
    return [
        name
        for name in environ
        if (
            name.upper().startswith("JOBGATE_")
            and not name.upper().startswith("JOBGATE_TEST_")
        )
        or name == "CREDENTIALS_DIRECTORY"
    ]


@pytest.fixture(autouse=True)
def _no_settings_from_outside(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the settings of whoever runs the tests out of them.

    A developer's shell, a container or a CI runner may set jobgate
    variables; a test that needs one sets it with ``monkeypatch``.
    """
    for name in jobgate_variables(os.environ):
        monkeypatch.delenv(name)


KC = Issuer("kc")  # Keycloak: exchanges
ENTRA = Issuer("entra")  # validates only
ROGUE = Issuer("rogue")  # trusted by nobody


#: Programs at their usual paths, for the live tests in the dev containers.
LIVE_PROGRAMS = {
    name: {"path": f"/usr/bin/{name}"}
    for name in ("sh", "id", "sleep", "true", "false", "hostname")
}


def running(*programs: str) -> dict[str, Any]:
    """Settings overrides that let freva run *programs* (from `LIVE_PROGRAMS`)."""
    callers = make_settings().model_dump()["callers"]
    callers["freva"]["programs"] = list(programs)
    callers["claw"]["programs"] = []
    return {
        "programs": {name: LIVE_PROGRAMS[name] for name in programs},
        "callers": callers,
    }


def make_settings(**overrides: Any) -> Settings:
    """Settings with two callers and two providers (one without exchange)."""
    values: dict[str, Any] = {
        "database_url": "sqlite+aiosqlite:///:memory:",
        "callers": {
            "freva": {
                "token_sha256": [sha256(FREVA_TOKEN)],
                "clients": ["freva"],
                "max_tokens_per_user": 3,
                "environment": ["FREVA_RUN_TOKEN"],
            },
            "claw": {
                "token_sha256": [sha256(CLAW_TOKEN)],
                "clients": ["climateclaw"],
                "programs": ["python"],
            },
        },
        "programs": {
            "freva-client": {
                "path": "/opt/freva/bin/freva-client",
                "args_prefix": ["plugin"],
            },
            "python": {"path": "/usr/bin/python3"},
        },
        "providers": {
            "kc": {
                "issuer": KC.url,
                "jwks_uri": f"{KC.url}/certs",
                "client_id": "jobgate",
                "client_secret": "gw-secret",
                "required_claims": {"realm_access.roles": ["hpc-user"]},
            },
            "entra": {
                "issuer": ENTRA.url,
                "jwks_uri": f"{ENTRA.url}/certs",
                "exchange": False,
                "user_claim": "onprem_sam",
                "required_claims": {"roles": "hpc"},
            },
        },
    }
    values.update(overrides)
    return Settings(**values)


@dataclass
class FakeExchange:
    """What the identity provider answers to a token exchange."""

    claims: dict[str, Any] = field(
        default_factory=lambda: {
            "azp": "jobgate",
            "realm_access": {"roles": ["hpc-user", "offline_access"]},
        }
    )
    answer: dict[str, Any] | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)


async def seed(oidc: OIDCAuth, exchange: FakeExchange) -> None:
    """Give every provider its issuer's key and fake the token endpoint."""
    for state in oidc._providers.values():
        await oidc._ensure_auth_initialized(state)
        assert state.verifier is not None
        cache = state.verifier._jwks_cache
        cache._keys = {
            i.kid: i.jwk() for i in (KC, ENTRA, ROGUE) if i.url == state.issuer
        }
        cache._fetched_at = time.monotonic()
        cache._fetch = mock.AsyncMock()  # type: ignore[method-assign]

    async def token_endpoint(
        method: str, endpoint_key: str, **kwargs: Any
    ) -> dict[str, Any]:
        exchange.calls.append({"endpoint": endpoint_key, **kwargs})
        if exchange.answer is not None:
            return exchange.answer
        # Like the real exchange: the same user, the claims of jobgate's client.
        subject = pyjwt.decode(
            kwargs["data"]["subject_token"], options={"verify_signature": False}
        )
        user = {k: subject[k] for k in ("sub", "preferred_username") if k in subject}
        token = KC.token(**{**user, **exchange.claims})
        return {"access_token": token, "expires_in": 300}

    oidc.make_oidc_request = token_endpoint  # type: ignore[method-assign]


@pytest.fixture
def exchange() -> FakeExchange:
    return FakeExchange()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def authenticator(exchange: FakeExchange) -> Authenticator:
    auth = Authenticator(make_settings())
    await seed(auth.oidc, exchange)
    return auth


class Clock:
    """A clock the tests move."""

    def __init__(self) -> None:
        self.now = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@dataclass
class FakeSlurm:
    """A Slurm for reflow's ``runner=``: records commands, keeps job states.

    ``states`` maps a job id to what the controller says (``squeue``) and
    ``accounted`` to what accounting says (``sacct``); a missing entry
    means "doesn't list it". ``refuse`` makes every command fail with that
    message, ``refuse_cancel`` only ``scancel``.
    """

    commands: list[list[str]] = field(default_factory=list)
    states: dict[str, str] = field(default_factory=dict)
    accounted: dict[str, str] = field(default_factory=dict)
    refuse: str = ""
    refuse_cancel: str = ""
    next_id: int = 1000

    def __call__(self, cmd: list[str], *, check: bool = True) -> CommandResult:
        self.commands.append(cmd)
        program = next(
            (Path(p).name for p in cmd if Path(p).name in SLURM_COMMANDS), ""
        )
        job = cmd[-1]
        if self.refuse or (program == "scancel" and self.refuse_cancel):
            return self._fail(cmd, self.refuse or self.refuse_cancel, check)
        if program == "sbatch":
            self.next_id += 1
            job = str(self.next_id)
            self.states[job] = "PENDING"
            return self._ok(cmd, job)
        if program == "scancel":
            self.states[cmd[-1]] = "CANCELLED"
            return self._ok(cmd)
        job = cmd[cmd.index("-j") + 1]
        table = self.accounted if program == "sacct" else self.states
        line = f"{job}|{table[job]}" if job in table else ""
        return self._ok(cmd, line)

    @staticmethod
    def _ok(cmd: list[str], stdout: str = "") -> CommandResult:
        return CommandResult(cmd=cmd, stdout=stdout, stderr="", returncode=0)

    @staticmethod
    def _fail(cmd: list[str], stderr: str, check: bool) -> CommandResult:
        result = CommandResult(cmd=cmd, stdout="", stderr=stderr, returncode=1)
        if check:
            raise ExecutorError(result)
        return result

    def ran(self, program: str) -> list[list[str]]:
        """Return the commands that ran *program*."""
        return [c for c in self.commands if any(Path(p).name == program for p in c)]


SLURM_COMMANDS = frozenset({"sbatch", "scancel", "sacct", "squeue"})


@dataclass
class Harness:
    client: TestClient[Any]
    clock: Clock
    exchange: FakeExchange
    users: dict[str, SystemUser]
    slurm: FakeSlurm

    def caller(self, token: str = FREVA_TOKEN) -> dict[str, str]:
        return {"Jobgate-Caller-Token": token}

    def headers(self, bearer: str, caller: str = FREVA_TOKEN) -> dict[str, str]:
        return {**self.caller(caller), "Authorization": f"Bearer {bearer}"}

    def audit(self, **filters: Any) -> list[AuditEvent]:
        """Return the app's audit entries, oldest first."""
        log = self.client.app.state.gateway.audit
        events: list[AuditEvent] = self.client.blocking_portal.call(
            lambda: log.entries(**filters)
        )
        return events

    def new_token(self, **body: Any) -> dict[str, Any]:
        response = self.client.post(
            "/api/v1/tokens", headers=self.headers(KC.token()), json=body
        )
        assert response.status_code == 201, response.text
        result: dict[str, Any] = response.json()
        return result


AppFactory = Callable[..., Harness]


@pytest.fixture
def make_app(tmp_path: Path, exchange: FakeExchange) -> Iterator[AppFactory]:
    """Start the app with a fresh SQLite database; settings can be changed."""
    clients: list[TestClient[Any]] = []

    def factory(*, real_scheduler: bool = False, **overrides: Any) -> Harness:
        """Start an app; *real_scheduler*: the system's Slurm and users."""
        db = tmp_path / f"jobgate-{len(clients)}.db"
        settings = make_settings(database_url=f"sqlite+aiosqlite:///{db}", **overrides)
        auth = Authenticator(settings)
        clock = Clock()
        users: dict[str, SystemUser] = {}
        slurm = FakeSlurm()
        app = create_app(
            settings,
            engine=create_engine(settings.database_url),
            authenticator=auth,
            clock=clock,
            system_users=lookup_system_user if real_scheduler else users.get,
            runner=None if real_scheduler else slurm,
            home=None if real_scheduler else "/home/jobgate",
        )
        client = TestClient(app)
        client.__enter__()
        clients.append(client)
        client.blocking_portal.call(seed, auth.oidc, exchange)
        return Harness(
            client=client, clock=clock, exchange=exchange, users=users, slurm=slurm
        )

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def gw(make_app: AppFactory) -> Harness:
    """The app with the default settings."""
    return make_app()
