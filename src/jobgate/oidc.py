"""From a user token a caller sends to an :class:`~jobgate.identity.Identity`.

The only module that talks to the identity providers (through py-oidc-auth).
"""

from __future__ import annotations

from py_oidc_auth import IdentityProvider, OIDCAuth
from py_oidc_auth.exceptions import InvalidRequest

from .config import Settings
from .errors import GatewayError
from .identity import Identity, missing_claims, user_name


def build_oidc(settings: Settings) -> OIDCAuth:
    """Return a py-oidc-auth instance that trusts the configured providers.

    Each provider accepts the tokens of every caller's clients (``azp``);
    that a token came through the *right* caller is checked afterwards.
    py-oidc-auth checks signatures, issuers, audiences and clients; the
    claims jobgate needs it checks itself (:func:`~jobgate.identity.missing_claims`).
    """
    clients = sorted(
        {c for caller in settings.callers.values() for c in caller.clients}
    )
    providers = [
        IdentityProvider(
            provider.discovery_url,
            audience=provider.audience,
            allowed_clients=clients,
            issuer=provider.issuer,
            jwks_uri=provider.jwks_uri,
            client_id=provider.client_id,
            client_secret=(
                provider.client_secret.get_secret_value()
                if provider.client_secret
                else None
            ),
        )
        for provider in settings.providers.values()
    ]
    return OIDCAuth(providers=providers)


class Authenticator:
    """Turns the user tokens callers send into identities.

    Parameters
    ----------
    settings : Settings
        Callers and providers.
    oidc : OIDCAuth | None
        The py-oidc-auth instance; ``None``: :func:`build_oidc`.

    """

    def __init__(self, settings: Settings, oidc: OIDCAuth | None = None) -> None:
        self.settings = settings
        self.oidc = oidc or build_oidc(settings)

    async def identify(self, bearer: str, caller: str) -> Identity:
        """Return who *bearer* (a user's IdP token) belongs to.

        1. The token is checked: signature, issuer, audience, expiry, client.
        2. Its client (``azp``) must be one of *caller*'s: a caller can only
           use tokens issued to it.
        3. With ``exchange`` (Keycloak) it is exchanged at its provider for
           one of the gateway's own client, whose claims count; without
           (Entra ID) its own claims count.
        4. Those claims must hold the provider's ``required_claims`` and a
           user name in ``user_claim``.

        Raises
        ------
        GatewayError
            401 for an invalid or untrusted token, 403 for a token of
            another caller's client or without the required claims, the
            provider's status if it refuses the exchange.

        """
        if not self.settings.providers:
            raise GatewayError(401, "No identity provider is configured.")
        try:
            subject = await self.oidc.verify_token(bearer)
            owner = self.settings.caller_of_client(subject.azp or "")
            if owner != caller:
                raise GatewayError(
                    403,
                    f"The token was issued to client {subject.azp!r}, "
                    f"which is not one of caller {caller!r}.",
                )
            found = self.settings.provider_for_issuer(subject.iss or "")
            if found is None:  # py-oidc-auth trusted it, so this is a config slip
                raise GatewayError(401, f"No provider for issuer {subject.iss!r}.")
            name, provider = found
            token = subject
            if provider.exchange:
                exchanged = await self.oidc.exchange_subject_token(bearer)
                token = await self.oidc.verify_token(
                    exchanged.access_token, check_client=False
                )
                if (token.iss, token.sub) != (subject.iss, subject.sub):
                    raise GatewayError(
                        502,
                        "The identity provider exchanged the token for one "
                        "of another user.",
                    )
        except InvalidRequest as exc:
            raise GatewayError(exc.status_code, exc.detail) from exc
        claims = token.model_dump(exclude_none=True)
        missing = missing_claims(claims, provider.required_claims)
        if missing:
            raise GatewayError(
                403, f"The token lacks required claims: {', '.join(missing)}."
            )
        return Identity(
            user=user_name(claims, provider.user_claim),
            subject=token.sub or "",
            issuer=token.iss or "",
            provider=name,
            caller=caller,
        )
