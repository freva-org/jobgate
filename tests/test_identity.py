"""From claims to a (system) user."""

from __future__ import annotations

import grp
import pwd
from typing import Any

import pytest

from jobgate.config import MultiUserConfig
from jobgate.errors import GatewayError
from jobgate.identity import (
    SystemUser,
    check_system_user,
    claim,
    lookup_system_user,
    missing_claims,
    user_name,
)

CLAIMS: dict[str, Any] = {
    "preferred_username": "jane",
    "realm_access": {"roles": ["hpc-user", "offline_access"]},
    "ldap_id": "uid=jane",
    "count": 3,
}


def test_claim_paths() -> None:
    assert claim(CLAIMS, "realm_access.roles") == ["hpc-user", "offline_access"]
    assert claim(CLAIMS, "realm_access.missing") is None
    assert claim(CLAIMS, "ldap_id.deeper") is None
    assert claim(CLAIMS, "nothing") is None


@pytest.mark.parametrize(
    ("required", "missing"),
    [
        ({}, []),
        ({"realm_access.roles": ["hpc-user"]}, []),
        ({"realm_access.roles": "hpc-user"}, []),
        ({"realm_access.roles": ["hpc-user", "admin"]}, ["realm_access.roles=admin"]),
        ({"ldap_id": "uid=jane"}, []),
        ({"ldap_id": "uid=joe"}, ["ldap_id=uid=joe"]),
        ({"groups": ["hpc"]}, ["groups=hpc"]),
        ({"count": 3}, []),
    ],
)
def test_missing_claims(required: dict[str, Any], missing: list[str]) -> None:
    assert missing_claims(CLAIMS, required) == missing


def test_the_claim_name_matters() -> None:
    # A role of that name elsewhere in the token does not count.
    claims = {"resource_access": {"other": {"roles": ["hpc-user"]}}}
    assert missing_claims(claims, {"realm_access.roles": ["hpc-user"]})


@pytest.mark.parametrize("name", ["jane", "b380001", "k204230", "j.doe", "a_b-c", "A1"])
def test_user_names(name: str) -> None:
    assert user_name({"u": name}, "u") == name


@pytest.mark.parametrize(
    "value",
    [None, "", "-x", ".hidden", "a b", "../etc", "a/b", "x" * 33, "jäne", 7, ["jane"]],
)
def test_bad_user_names(value: Any) -> None:
    with pytest.raises(GatewayError) as err:
        user_name({"u": value}, "u")
    assert err.value.status_code == 403


POLICY = MultiUserConfig(allowed_groups=["hpc", "freva"], min_uid=1000)


def test_system_user_allowed() -> None:
    check_system_user(SystemUser("jane", 20001, frozenset({"users", "freva"})), POLICY)


@pytest.mark.parametrize(
    "user",
    [
        None,
        SystemUser("svc", 999, frozenset({"hpc"})),
        SystemUser("joe", 2000, frozenset({"users"})),
    ],
)
def test_system_user_refused(user: SystemUser | None) -> None:
    with pytest.raises(GatewayError) as err:
        check_system_user(user, POLICY)
    assert err.value.status_code == 403


def test_lookup_system_user() -> None:
    """root, not whoever runs the tests: the dev containers run as your uid,
    which has no passwd entry there.
    """
    root = pwd.getpwnam("root")
    found = lookup_system_user("root")
    assert found is not None
    assert (found.uid, found.home) == (0, root.pw_dir)
    assert grp.getgrgid(root.pw_gid).gr_name in found.groups
    assert lookup_system_user("no-such-user-jobgate") is None
