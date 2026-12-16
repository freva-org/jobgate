"""The jobgate command."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from conftest import make_settings

from jobgate import __version__
from jobgate.cli import is_loopback, listener_problems, main
from jobgate.tokens import sha256


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("localhost", True),
        ("0.0.0.0", False),
        ("10.1.2.3", False),
        ("jobgate.example.org", False),
    ],
)
def test_is_loopback(host: str, loopback: bool) -> None:
    assert is_loopback(host) is loopback


def test_listener_problems(tmp_path: Path) -> None:
    assert listener_problems(make_settings(), euid=1000) == []
    assert "root" in listener_problems(make_settings(), euid=0)[0]
    assert listener_problems(make_settings(allow_root=True), euid=0) == []
    exposed = make_settings(host="0.0.0.0")
    assert "plain HTTP" in listener_problems(exposed, euid=1000)[0]
    assert (
        listener_problems(
            make_settings(host="0.0.0.0", allow_plain_http=True), euid=1000
        )
        == []
    )
    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    cert.write_text("x")
    tls = make_settings(host="0.0.0.0", tls_cert=cert, tls_key=key)
    assert listener_problems(tls, euid=1000) == [f"no such file: {key}"]
    key.write_text("x")
    assert listener_problems(tls, euid=1000) == []


def test_version_and_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert __version__ in capsys.readouterr().out
    assert main([]) == 2
    assert main(["--help"]) == 0
    assert "caller-token" in capsys.readouterr().out
    assert main(["frobnicate"]) == 2


def test_caller_token(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["caller-token", "--name", "freva"]) == 0
    out = capsys.readouterr().out
    token = next(w for w in out.split() if w.startswith("jgc_"))
    assert "[callers.freva]" in out and sha256(token) in out


def test_config_masks_secrets(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = tmp_path / "jobgate.toml"
    config.write_text(
        '[providers.kc]\ndiscovery_url = "https://kc/x"\nclient_id = "jobgate"\n'
    )
    config.chmod(0o600)
    monkeypatch.setenv("JOBGATE_PROVIDERS__KC__CLIENT_SECRET", "very-secret")
    assert main(["config", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert '"client_id": "jobgate"' in out and "very-secret" not in out
    assert main(["config", "--config", str(tmp_path / "missing.toml")]) == 2


def test_serve_refuses(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["serve", "--host", "0.0.0.0"]) == 2
    assert "plain HTTP" in capsys.readouterr().err


def test_migrate(tmp_path: Path) -> None:
    db = tmp_path / "jobgate.db"
    assert main(["migrate", "--database-url", f"sqlite+aiosqlite:///{db}"]) == 0
    with closing(sqlite3.connect(db)) as connection:
        tables = {r[0] for r in connection.execute("select name from sqlite_master")}
    assert {"api_tokens", "alembic_version"} <= tables
    # Running again changes nothing.
    assert main(["migrate", "--database-url", f"sqlite+aiosqlite:///{db}"]) == 0
