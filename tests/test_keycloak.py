"""Token exchange against a real Keycloak (``just test-keycloak``).

Skipped unless ``JOBGATE_TEST_KEYCLOAK`` names the Keycloak of
``dev-env/compose.yaml``, with its realm ``jobgate`` imported.
"""

from __future__ import annotations

import os

import httpx
import pytest

from jobgate.config import Settings
from jobgate.errors import GatewayError
from jobgate.oidc import Authenticator
from jobgate.tokens import sha256

KEYCLOAK = os.environ.get("JOBGATE_TEST_KEYCLOAK", "")
REALM = f"{KEYCLOAK}/realms/jobgate"

pytestmark = [
    pytest.mark.skipif(not KEYCLOAK, reason="set JOBGATE_TEST_KEYCLOAK"),
    pytest.mark.anyio,
]


def user_token(
    username: str, client: str = "freva", secret: str = "freva-secret"
) -> str:
    """Log *username* in at *client* (password grant, dev only)."""
    response = httpx.post(
        f"{REALM}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": client,
            "client_secret": secret,
            "username": username,
            "password": "secret",
            "scope": "openid",
        },
        timeout=10,
    )
    response.raise_for_status()
    token: str = response.json()["access_token"]
    return token


@pytest.fixture
def authenticator() -> Authenticator:
    settings = Settings(
        callers={"freva": {"token_sha256": [sha256("x")], "clients": ["freva"]}},
        providers={
            "dev": {
                "discovery_url": f"{REALM}/.well-known/openid-configuration",
                "client_id": "jobgate",
                "client_secret": "jobgate-secret",
                "required_claims": {"realm_access.roles": ["hpc-user"]},
            }
        },
    )
    return Authenticator(settings)


async def test_exchange_gives_the_identity(authenticator: Authenticator) -> None:
    identity = await authenticator.identify(user_token("jane"), "freva")
    assert identity.user == "jane"
    assert identity.issuer == REALM
    assert identity.provider == "dev" and identity.caller == "freva"


async def test_user_without_the_role(authenticator: Authenticator) -> None:
    with pytest.raises(GatewayError) as err:
        await authenticator.identify(user_token("joe"), "freva")
    assert err.value.status_code == 403
    assert "realm_access.roles=hpc-user" in err.value.detail


async def test_token_of_another_caller(authenticator: Authenticator) -> None:
    with pytest.raises(GatewayError) as err:
        await authenticator.identify(user_token("jane"), "claw")
    assert err.value.status_code == 403
