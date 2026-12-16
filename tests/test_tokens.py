"""Making, parsing and checking tokens."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from jobgate.tokens import (
    digest_matches,
    expiry,
    new_caller_token,
    new_token,
    parse_token,
    sha256,
)


def test_new_token_round_trip() -> None:
    token = new_token()
    parsed = parse_token(token.token)
    assert parsed is not None
    token_id, secret = parsed
    assert token_id == token.id and sha256(secret) == token.secret_hash
    assert secret not in token.secret_hash


def test_tokens_differ() -> None:
    assert len({new_token().token for _ in range(50)}) == 50


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "jg",
        "jg_",
        "jg_0123456789abcdef_",
        "xx_0123456789abcdef_s",
        "jg_0123456789ABCDEF_s",
        "jg_0123_s",
        "Bearer jg_0123456789abcdef_s",
    ],
)
def test_parse_rejects(bad: str) -> None:
    assert parse_token(bad) is None


def test_secret_may_contain_underscores() -> None:
    assert parse_token("jg_0123456789abcdef_a_b") == ("0123456789abcdef", "a_b")


def test_digest_matches() -> None:
    assert digest_matches("x", ["0" * 64, sha256("x")])
    assert not digest_matches("x", [sha256("y")])
    assert not digest_matches("x", [])


def test_caller_token() -> None:
    token, digest = new_caller_token()
    assert token.startswith("jgc_") and sha256(token) == digest


def test_expiry() -> None:
    now = datetime(2027, 1, 1, tzinfo=UTC)
    week, year = timedelta(days=7), timedelta(days=365)
    assert expiry(None, now=now, max_lifetime=week) == now + week
    assert expiry(now + year, now=now, max_lifetime=week) == now + week
    assert expiry(
        now + timedelta(days=1), now=now, max_lifetime=week
    ) == now + timedelta(days=1)
    with pytest.raises(ValueError, match="future"):
        expiry(now, now=now, max_lifetime=week)
