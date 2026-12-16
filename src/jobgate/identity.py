"""Who a user is: from token claims to a (system) user.

The checks are pure functions; :func:`lookup_system_user` is the only one
that reads the system's user database.
"""

from __future__ import annotations

import grp
import os
import pwd
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .config import MultiUserConfig
from .errors import GatewayError

#: What a user name may look like. It ends up in ``sudo -u <user>`` and in
#: file paths, so: letters, digits, ``.``, ``_`` and ``-``, not starting
#: with ``-`` or ``.``, at most 32 characters (the usual Linux limit).
USER_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,31}")


@dataclass(frozen=True)
class Identity:
    """A user, as an identity provider vouched for them through a caller."""

    user: str
    """The (system) user name, from the provider's ``user_claim``."""
    subject: str
    """The provider's ``sub``."""
    issuer: str
    """The provider's ``iss``."""
    provider: str
    """Name of the provider in the configuration."""
    caller: str
    """Name of the caller that sent the user's token."""


def claim(claims: Mapping[str, Any], path: str) -> Any:
    """Return the claim at the dotted *path*, ``None`` if it is missing.

    ``realm_access.roles`` reads ``claims["realm_access"]["roles"]``.
    """
    value: Any = claims
    for key in path.split("."):
        if not isinstance(value, Mapping) or key not in value:
            return None
        value = value[key]
    return value


def missing_claims(claims: Mapping[str, Any], required: Mapping[str, Any]) -> list[str]:
    """Return what of *required* the *claims* lack, as ``path=value``.

    Each path of *required* maps to a value or a list of values; the claim
    there must hold every one of them. A list claim holds a value if the
    value is in it; any other claim if it equals the value.

    >>> missing_claims({"realm_access": {"roles": ["hpc-user"]}},
    ...                {"realm_access.roles": ["hpc-user", "ldap"]})
    ['realm_access.roles=ldap']
    """
    missing: list[str] = []
    for path, wanted in required.items():
        values = wanted if isinstance(wanted, list) else [wanted]
        have = claim(claims, path)
        for value in values:
            held = value in have if isinstance(have, list) else have == value
            if not held:
                missing.append(f"{path}={value}")
    return missing


def user_name(claims: Mapping[str, Any], user_claim: str) -> str:
    """Return the user name the *user_claim* holds.

    Raises
    ------
    GatewayError
        403 if the claim is missing or is no plain user name.

    """
    value = claim(claims, user_claim)
    if not isinstance(value, str) or not USER_NAME.fullmatch(value):
        raise GatewayError(
            403, f"The token's {user_claim!r} claim holds no valid user name."
        )
    return value


@dataclass(frozen=True)
class SystemUser:
    """A user of the system the jobs run on."""

    name: str
    uid: int
    groups: frozenset[str]
    home: str = ""
    """The home directory; jobs run there unless the caller says otherwise."""


def check_system_user(user: SystemUser | None, policy: MultiUserConfig) -> None:
    """Refuse a user the gateway may not act for in multi-user mode.

    Raises
    ------
    GatewayError
        403 for an unknown user, a uid below ``min_uid`` or a user in none
        of the ``allowed_groups``.

    """
    if user is None:
        raise GatewayError(403, "No such user on this system.")
    if user.uid < policy.min_uid:
        raise GatewayError(403, f"User {user.name!r} is a system account.")
    if not user.groups & set(policy.allowed_groups):
        raise GatewayError(
            403, f"User {user.name!r} is in none of the groups jobgate serves."
        )


def lookup_system_user(name: str) -> SystemUser | None:
    """Look *name* up in the system's user and group database.

    Returns ``None`` for an unknown user.
    """
    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        return None
    groups: set[str] = set()
    for gid in os.getgrouplist(name, entry.pw_gid):
        try:
            groups.add(grp.getgrgid(gid).gr_name)
        except KeyError:
            continue
    return SystemUser(
        name=name, uid=entry.pw_uid, groups=frozenset(groups), home=entry.pw_dir
    )
