"""Token exchange against a real Keycloak (``just test-keycloak``).

Skipped unless ``JOBGATE_TEST_KEYCLOAK`` names the Keycloak of
``dev-env/compose.yaml``, with its realm ``jobgate`` imported.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import pytest
from py_oidc_auth_client import Config, TokenStore, exchange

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
    """Log *username* in at *client* (password grant, dev only).

    Without *secret*, *client* is a public one.
    """
    response = httpx.post(
        f"{REALM}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": client,
            **({"client_secret": secret} if secret else {}),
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


def exchanged_at_freva(token: str, store: Path) -> str:
    """Exchange a user's freva-cli *token* for a freva one, as freva-rest would."""
    config = Config.from_discovery(
        REALM, client_id="freva", client_secret="freva-secret"
    )
    exchanged = exchange(config=config, subject=token, store=TokenStore(store))
    access: str = exchanged["access_token"]
    return access


async def test_cli_login_exchanged_by_the_caller(
    authenticator: Authenticator, tmp_path: Path
) -> None:
    """A login at freva-cli, exchanged by freva, is freva's to send (try-jobgate)."""
    token = exchanged_at_freva(user_token("jane", "freva-cli", ""), tmp_path)
    identity = await authenticator.identify(token, "freva")
    assert identity.user == "jane" and identity.caller == "freva"


async def test_cli_login_not_exchanged(authenticator: Authenticator) -> None:
    """freva can't pass on its user's freva-cli token as it is."""
    with pytest.raises(GatewayError) as err:
        await authenticator.identify(user_token("jane", "freva-cli", ""), "freva")
    assert err.value.status_code in {401, 403}
