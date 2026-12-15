"""Gateway API tokens in the database."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from .db import ApiToken
from .errors import GatewayError
from .identity import Identity
from .tokens import NewToken, digest_matches, parse_token


@dataclass(frozen=True)
class TokenRecord:
    """A stored gateway token, without its secret."""

    id: str
    username: str
    subject: str
    issuer: str
    provider: str
    caller: str
    label: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None

    def live(self, now: datetime) -> bool:
        """Whether the token is neither revoked nor expired at *now*."""
        return self.revoked_at is None and now < self.expires_at

    @property
    def identity(self) -> Identity:
        """The user the token stands for, through its caller."""
        return Identity(
            user=self.username,
            subject=self.subject,
            issuer=self.issuer,
            provider=self.provider,
            caller=self.caller,
        )


def _record(row: ApiToken) -> TokenRecord:
    return TokenRecord(
        id=row.id,
        username=row.username,
        subject=row.subject,
        issuer=row.issuer,
        provider=row.provider,
        caller=row.caller,
        label=row.label,
        created_at=row.created_at,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
    )


def _owned_by(identity: Identity) -> ColumnElement[bool]:
    return (
        (ApiToken.issuer == identity.issuer)
        & (ApiToken.subject == identity.subject)
        & (ApiToken.caller == identity.caller)
    )


class TokenStore:
    """Gateway tokens, in the database of *engine*."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._session = async_sessionmaker(engine, expire_on_commit=False)

    async def add(
        self,
        token: NewToken,
        identity: Identity,
        *,
        label: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> TokenRecord:
        """Store a new token for *identity*."""
        row = ApiToken(
            id=token.id,
            secret_hash=token.secret_hash,
            username=identity.user,
            subject=identity.subject,
            issuer=identity.issuer,
            provider=identity.provider,
            caller=identity.caller,
            label=label,
            created_at=created_at,
            expires_at=expires_at,
            revoked_at=None,
        )
        async with self._session.begin() as session:
            session.add(row)
        return _record(row)

    async def count_live(self, identity: Identity, now: datetime) -> int:
        """Count the live tokens of *identity* (user and caller)."""
        query = (
            select(func.count())
            .select_from(ApiToken)
            .where(_owned_by(identity))
            .where(ApiToken.revoked_at.is_(None))
            .where(ApiToken.expires_at > now)
        )
        async with self._session() as session:
            return int((await session.execute(query)).scalar_one())

    async def list(self, identity: Identity, now: datetime) -> list[TokenRecord]:
        """Return the live tokens of *identity*, newest first."""
        query = (
            select(ApiToken)
            .where(_owned_by(identity))
            .where(ApiToken.revoked_at.is_(None))
            .where(ApiToken.expires_at > now)
            .order_by(ApiToken.created_at.desc())
        )
        async with self._session() as session:
            return [_record(row) for row in (await session.scalars(query))]

    async def revoke(self, token_id: str, identity: Identity, now: datetime) -> bool:
        """Revoke a token of *identity*; ``False`` if it has no such live one."""
        async with self._session.begin() as session:
            row = await session.get(ApiToken, token_id)
            if (
                row is None
                or (row.issuer, row.subject, row.caller)
                != (identity.issuer, identity.subject, identity.caller)
                or row.revoked_at is not None
                or row.expires_at <= now
            ):
                return False
            row.revoked_at = now
            return True

    async def authenticate(self, token: str, caller: str, now: datetime) -> TokenRecord:
        """Return the record of a presented gateway *token*.

        Raises
        ------
        GatewayError
            401 if it is malformed, unknown, wrong, revoked or expired, or
            belongs to another caller.

        """
        parsed = parse_token(token)
        if parsed is None:
            raise GatewayError(401, "Not a jobgate token.")
        token_id, secret = parsed
        async with self._session() as session:
            row = await session.get(ApiToken, token_id)
        # One answer for every failure: it does not tell which part was wrong.
        refused = GatewayError(401, "Invalid or expired token.")
        if row is None or not digest_matches(secret, [row.secret_hash]):
            raise refused
        record = _record(row)
        if not record.live(now) or record.caller != caller:
            raise refused
        return record
