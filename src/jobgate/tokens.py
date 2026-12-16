"""Gateway API tokens and caller server tokens: making, parsing, checking.

Pure functions; storing tokens is :mod:`jobgate.store`'s job.

A gateway token is ``jg_<id>_<secret>``: the id finds the record, the
secret proves possession. Only a SHA-256 of the secret is stored. The
secrets are 256 random bits, so a fast hash is enough; a slow password hash
would add nothing.

A caller's server token is ``jgc_<secret>``; the configuration holds only its
SHA-256 (see ``jobgate caller-token``).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

TOKEN_PREFIX = "jg"  # noqa: S105 (a prefix, not a secret)
CALLER_PREFIX = "jgc"


def sha256(value: str) -> str:
    """Return the SHA-256 hex digest of *value*."""
    return hashlib.sha256(value.encode()).hexdigest()


def digest_matches(value: str, digests: Iterable[str]) -> bool:
    """Whether *value* hashes to one of *digests*, in constant time.

    Every digest is compared, also after a match, so the time taken does not
    tell which one matched.
    """
    candidate = sha256(value)
    found = False
    for digest in digests:
        found |= hmac.compare_digest(candidate, digest)
    return found


@dataclass(frozen=True)
class NewToken:
    """A freshly made gateway token; ``token`` is shown once, never stored."""

    id: str
    secret_hash: str
    token: str


def new_token() -> NewToken:
    """Make a gateway token."""
    token_id = secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    return NewToken(
        id=token_id,
        secret_hash=sha256(secret),
        token=f"{TOKEN_PREFIX}_{token_id}_{secret}",
    )


def parse_token(token: str) -> tuple[str, str] | None:
    """Split a gateway token into ``(id, secret)``; ``None`` if it is none.

    The id is hex, the secret URL-safe base64 (which may contain ``_``).
    """
    prefix, _, rest = token.partition("_")
    token_id, _, secret = rest.partition("_")
    if prefix != TOKEN_PREFIX or not secret:
        return None
    if len(token_id) != 16 or any(c not in "0123456789abcdef" for c in token_id):
        return None
    return token_id, secret


def new_caller_token() -> tuple[str, str]:
    """Make a caller server token; returns ``(token, its SHA-256)``."""
    token = f"{CALLER_PREFIX}_{secrets.token_urlsafe(32)}"
    return token, sha256(token)


def expiry(
    requested: datetime | None, *, now: datetime, max_lifetime: timedelta
) -> datetime:
    """Return when a new token expires: as requested, at most *max_lifetime*.

    Raises
    ------
    ValueError
        If *requested* is not in the future.

    """
    latest = now + max_lifetime
    if requested is None:
        return latest
    if requested <= now:
        raise ValueError("expires_at must be in the future")
    return min(requested, latest)
