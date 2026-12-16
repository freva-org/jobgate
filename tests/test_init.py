"""``jobgate init`` and the settings reference."""

from __future__ import annotations

import stat
import tomllib
from pathlib import Path

import pytest

from jobgate.cli import main
from jobgate.config import load_settings, settings_of
from jobgate.init import Choices, check_config, render_config
from jobgate.settingsdoc import main as write_reference
from jobgate.settingsdoc import options, reference_markdown, toml_value
from jobgate.tokens import sha256

REFERENCE = Path(__file__).parent.parent / "docs" / "admin" / "settings.md"


def test_every_setting_is_in_a_fresh_file() -> None:
    text = render_config(Choices())
    for option in options():
        name = option.key.rsplit(".", 1)[-1]
        assert f"{name} = " in text, option.key
    assert check_config(text).mode == "single-user"  # all commented: defaults
    assert tomllib.loads(text) == {}


def test_chosen_values_are_set() -> None:
    text = render_config(
        Choices(
            values={"port": 8443, "scheduler.queues": ["shared"]},
            provider="dkrz",
            provider_values={"discovery_url": "https://kc/x", "client_id": "jobgate"},
        )
    )
    data = tomllib.loads(text)
    assert data["port"] == 8443
    assert data["scheduler"] == {"queues": ["shared"]}
    assert data["providers"] == {
        "dkrz": {"discovery_url": "https://kc/x", "client_id": "jobgate"}
    }
    assert "JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET" in text
    assert "client_secret =" not in data["providers"]["dkrz"]


def test_init_writes_a_private_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "jobgate.toml"
    argv = [
        "init", "-o", str(out), "--mode", "multi-user", "--allowed-group", "hpc",
        "--public-url", "https://jobgate.example.org/", "--host", "0.0.0.0",
        "--behind-proxy", "--scheduler", "pbs", "--queue", "compute",
        "--provider", "dkrz", "--discovery-url", "https://kc/x", "--client-id", "jg",
        "--caller", "freva", "--caller-client", "freva-web",
    ]  # fmt: skip
    assert main(argv) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    err = capsys.readouterr().err
    [token] = [word for word in err.split() if word.startswith("jgc_")]
    settings = load_settings(["--config", str(out)], environ={})
    assert settings.mode == "multi-user"
    assert settings.public_url == "https://jobgate.example.org"
    assert settings.allow_plain_http
    assert settings.scheduler.queue == "compute"
    assert settings.scheduler.type == "pbs"
    assert settings.callers["freva"].clients == ["freva-web"]
    assert settings.callers["freva"].token_sha256 == [sha256(token)]
    assert token not in out.read_text()
    # A caller runs freva-client by default, so init defines it.
    program = settings.programs["freva-client"]
    assert program.path.endswith("/freva-client") and program.args_prefix == ["plugin"]


def test_init_caller_variables_and_freva_client(
    capsys: pytest.CaptureFixture[str],
) -> None:
    argv = ["init", "-o", "-", "--caller", "freva", "--caller-env", "FREVA_RUN_TOKEN"]
    assert main([*argv, "--freva-client", "/opt/freva/bin/freva-client"]) == 0
    values = tomllib.loads(capsys.readouterr().out)
    assert values["callers"]["freva"]["environment"] == ["FREVA_RUN_TOKEN"]
    assert values["programs"]["freva-client"] == {
        "path": "/opt/freva/bin/freva-client",
        "args_prefix": ["plugin"],
    }


def test_init_never_overwrites_unasked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "jobgate.toml"
    out.write_text("# mine\n")
    assert main(["init", "-o", str(out)]) == 2
    assert out.read_text() == "# mine\n"
    assert "--force" in capsys.readouterr().err
    assert main(["init", "-o", str(out), "--force"]) == 0
    assert out.read_text() != "# mine\n"


def test_init_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init", "-o", "-", "--port", "8443"]) == 0
    assert tomllib.loads(capsys.readouterr().out) == {"port": 8443}


@pytest.mark.parametrize(
    ("argv", "complaint"),
    [
        (["--mode", "multi-user"], "--allowed-group"),
        (["--tls-cert", "/c.pem"], "tls_key"),
        (["--public-url", "jobgate.example.org"], "public_url"),
    ],
)
def test_init_refuses_bad_settings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], argv: list[str], complaint: str
) -> None:
    out = tmp_path / "jobgate.toml"
    assert main(["init", "-o", str(out), *argv]) == 2
    assert complaint in capsys.readouterr().err
    assert not out.exists()


def test_toml_values() -> None:
    assert toml_value(True) == "true"
    assert toml_value(Path("/a b")) == '"/a b"'
    assert toml_value({"a.b": ["x"]}) == '{ "a.b" = ["x"] }'
    assert toml_value({}) == "{}"
    with pytest.raises(TypeError):
        toml_value(object())


def test_reference_lists_every_setting_three_ways() -> None:
    text = reference_markdown()
    for option in options():
        assert f"### `{option.key}`" in text
        assert f"`{option.env}`" in text
    assert "`--multi-user.allowed-groups`" in text
    assert "`JOBGATE_PROVIDERS__<NAME>__CLIENT_SECRET`" in text


def test_reference_page_is_current() -> None:
    """docs/admin/settings.md matches the code: `just docs` rewrites it."""
    assert REFERENCE.read_text(encoding="utf-8") == reference_markdown(), (
        "docs/admin/settings.md is stale: run `just docs`"
    )


def test_reference_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "settings.md"
    assert write_reference([str(out)]) == 0
    assert out.read_text() == reference_markdown()
    assert write_reference([]) == 0
    assert capsys.readouterr().out == reference_markdown()


def test_init_reports_an_unwritable_place(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "missing-directory" / "jobgate.toml"
    assert main(["init", "-o", str(out)]) == 2
    assert "can't write" in capsys.readouterr().err


def test_settings_of_reads_nothing_else(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBGATE_PORT", "9999")
    monkeypatch.setenv("JOBGATE_CONFIG", "/nonexistent.toml")
    assert settings_of().port == 7777
    assert settings_of(port=8443).port == 8443
    assert check_config("port = 8443\n").port == 8443
