"""The audit log: what it keeps, how long, and ``jobgate audit``."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from jobgate.audit import AuditEvent, AuditLog, entry_line, event_for
from jobgate.cli import main, parse_when
from jobgate.db import create_engine, migrate
from jobgate.identity import Identity

T0 = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
JANE = Identity(
    user="jane", subject="sub-jane", issuer="https://kc", provider="kc", caller="freva"
)


async def new_log(path: Path, **kwargs: int | None) -> AuditLog:
    engine = create_engine(f"sqlite+aiosqlite:///{path}")
    await migrate(engine)
    return AuditLog(engine, **kwargs)  # type: ignore[arg-type]


def test_event_of_a_user_and_of_a_caller_only() -> None:
    event = event_for("job.submit", "ok", T0, identity=JANE, job_id="j1")
    assert (event.user, event.caller, event.subject, event.job_id) == (
        "jane",
        "freva",
        "sub-jane",
        "j1",
    )
    anonymous = event_for("job.submit", "refused", T0, caller="freva")
    assert (anonymous.user, anonymous.caller) == (None, "freva")


def test_entry_line_leaves_out_what_is_unknown() -> None:
    line = json.loads(entry_line(AuditEvent("token.revoke", "ok", T0, caller="freva")))
    assert line == {
        "at": "2027-01-04T09:00:00+00:00",
        "action": "token.revoke",
        "outcome": "ok",
        "caller": "freva",
    }


@pytest.mark.anyio
async def test_entries_and_filters(tmp_path: Path) -> None:
    log = await new_log(tmp_path / "a.db")
    for minutes, action, outcome, user in [
        (0, "token.create", "ok", "jane"),
        (1, "job.submit", "ok", "jane"),
        (2, "job.submit", "refused", "joe"),
        (3, "job.cancel", "ok", "jane"),
    ]:
        at = T0 + timedelta(minutes=minutes)
        identity = Identity(user, f"sub-{user}", "https://kc", "kc", "freva")
        await log.record(event_for(action, outcome, at, identity=identity))  # type: ignore[arg-type]
    everything = await log.entries()
    assert [e.action for e in everything] == [
        "token.create",
        "job.submit",
        "job.submit",
        "job.cancel",
    ]
    assert [e.user for e in await log.entries(action="job.submit")] == ["jane", "joe"]
    assert [e.action for e in await log.entries(user="joe")] == ["job.submit"]
    assert len(await log.entries(outcome="ok", caller="freva")) == 3
    window = await log.entries(
        since=T0 + timedelta(minutes=1), until=T0 + timedelta(minutes=3)
    )
    assert [e.outcome for e in window] == ["ok", "refused"]
    # The newest N, still oldest first.
    assert [e.action for e in await log.entries(limit=2)] == [
        "job.submit",
        "job.cancel",
    ]
    assert (await log.entries())[0].at == T0


@pytest.mark.anyio
async def test_retention(tmp_path: Path) -> None:
    log = await new_log(tmp_path / "r.db", retention_days=30)
    await log.record(AuditEvent("token.create", "ok", T0))
    # The next write, a day later, purges; nothing is old enough yet.
    await log.record(AuditEvent("job.submit", "ok", T0 + timedelta(days=1)))
    assert len(await log.entries()) == 2
    # 31 days on, the first entry goes.
    await log.record(AuditEvent("job.cancel", "ok", T0 + timedelta(days=31)))
    assert [e.action for e in await log.entries()] == ["job.submit", "job.cancel"]
    assert await log.purge(T0 + timedelta(days=100)) == 2


@pytest.mark.anyio
async def test_without_retention_nothing_goes(tmp_path: Path) -> None:
    log = await new_log(tmp_path / "k.db")
    await log.record(AuditEvent("token.create", "ok", T0))
    assert await log.purge(T0 + timedelta(days=10_000)) == 0
    assert len(await log.entries()) == 1


# --- jobgate audit -----------------------------------------------------------------


def test_parse_when() -> None:
    assert parse_when("7d", T0) == T0 - timedelta(days=7)
    assert parse_when("12h", T0) == T0 - timedelta(hours=12)
    assert parse_when("30m", T0) == T0 - timedelta(minutes=30)
    assert parse_when("2026-12-01", T0) == datetime(2026, 12, 1, tzinfo=UTC)
    with pytest.raises(Exception, match="ISO time"):
        parse_when("last week", T0)


def test_jobgate_audit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "cli.db"

    async def seed() -> None:
        log = await new_log(db)
        await log.record(event_for("job.submit", "ok", T0, identity=JANE))
        await log.record(event_for("job.submit", "refused", T0, caller="freva"))

    asyncio.run(seed())
    config = tmp_path / "jobgate.toml"
    config.write_text(f'database_url = "sqlite+aiosqlite:///{db}"\n')
    config.chmod(0o600)

    def run(*args: str) -> list[dict[str, object]]:
        assert main(["audit", "--config", str(config), *args]) == 0
        return [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    assert [e["outcome"] for e in run()] == ["ok", "refused"]
    assert [e["outcome"] for e in run("--outcome", "refused")] == ["refused"]
    assert [e.get("user") for e in run("--user", "jane", "--since", "2027-01-01")] == [
        "jane"
    ]
    assert main(["audit", "--config", str(config), "--purge"]) == 0
    captured = capsys.readouterr()
    assert "deleted 0 old entries" in captured.err
    assert len(captured.out.splitlines()) == 2


def test_jobgate_audit_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["audit", "--help"]) == 0
    assert "--since" in capsys.readouterr().out


def test_jobgate_audit_refuses_a_readable_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "jobgate.toml"
    config.write_text("")
    config.chmod(0o644)
    assert main(["audit", "--config", str(config)]) == 2
    assert "others may read it" in capsys.readouterr().err
