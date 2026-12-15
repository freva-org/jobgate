"""Which caller (a service such as freva-rest) is making a request."""

from __future__ import annotations

from collections.abc import Mapping

from .config import CallerConfig
from .errors import GatewayError
from .tokens import digest_matches

#: The header a caller sends its server token in.
CALLER_HEADER = "Jobgate-Caller-Token"


def authenticate_caller(
    presented: str | None, callers: Mapping[str, CallerConfig]
) -> str:
    """Return the name of the caller whose server token was *presented*.

    Raises
    ------
    GatewayError
        401 without a token, or with one no caller has.

    """
    if not presented:
        raise GatewayError(401, f"Missing {CALLER_HEADER} header.")
    matches = [
        name
        for name, caller in callers.items()
        if digest_matches(presented, caller.token_sha256)
    ]
    if len(matches) != 1:
        raise GatewayError(401, "Unknown caller token.")
    return matches[0]
