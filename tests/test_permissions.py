"""Config and secrets files others may read are refused, unless ``--dev``."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from jobgate.cli import main
from jobgate.config import (
    UnsafeFileError,
    load_settings,
    permission_problem,
    split_dev_flag,
)

ROOT, SERVICE = 0, 990


@pytest.mark.parametrize(
    ("mode", "owner"),
    [
        (0o600, SERVICE),
        (0o400, SERVICE),  # systemd credentials
        (0o640, ROOT),  # root:jobgate, the service reads but can't change it
        (0o440, ROOT),
        (0o600, ROOT),
    ],
)
def test_private_enough(mode: int, owner: int) -> None:
    assert permission_problem(mode, owner) is None


@pytest.mark.parametrize(
    ("mode", "owner", "problem"),
    [
        (0o644, SERVICE, "others may read"),
        (0o604, ROOT, "others may read"),
        (0o602, SERVICE, "others may write"),
        (0o601, SERVICE, "others may execute"),
        (0o620, SERVICE, "group may write"),
        (0o660, ROOT, "group may write"),
        (0o640, SERVICE, "owner isn't root"),
    ],
)
def test_too_open(mode: int, owner: int, problem: str) -> None:
    found = permission_problem(mode, owner)
    assert found is not None and problem in found


def test_split_dev_flag() -> None:
    assert split_dev_flag(["--dev", "--port", "1"]) == (True, ["--port", "1"])
    assert split_dev_flag(["--port", "1"]) == (False, ["--port", "1"])


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "jobgate.toml"
    path.write_text("port = 9000\n")
    return path


def test_readable_config_refused(config: Path) -> None:
    config.chmod(0o644)
    with pytest.raises(UnsafeFileError, match=r"others may read it \(mode 0644\)"):
        load_settings(["--config", str(config)], environ={})


def test_readable_config_from_the_environment_refused(config: Path) -> None:
    config.chmod(0o644)
    with pytest.raises(UnsafeFileError):
        load_settings([], environ={"JOBGATE_CONFIG": str(config)})


def test_private_config_loads(config: Path) -> None:
    config.chmod(0o600)
    assert load_settings(["--config", str(config)], environ={}).port == 9000


def test_root_owned_group_readable(config: Path) -> None:
    config.chmod(0o640)
    if os.getuid() == 0:  # the tests may run as root, e.g. in a container
        assert load_settings(["--config", str(config)], environ={}).port == 9000
    else:
        with pytest.raises(UnsafeFileError, match="owner isn't root"):
            load_settings(["--config", str(config)], environ={})


def test_dev_lets_it_through(config: Path) -> None:
    config.chmod(0o644)
    settings = load_settings(["--dev", "--config", str(config)], environ={})
    assert settings.port == 9000


def test_readable_secret_file_refused(config: Path, tmp_path: Path) -> None:
    config.chmod(0o600)
    secrets = tmp_path / "credentials"
    (secrets / "nested").mkdir(parents=True)
    secret = secrets / "nested" / "JOBGATE_PORT"
    secret.write_text("9001")
    secret.chmod(0o644)
    argv = ["--config", str(config), "--secrets-dir", str(secrets)]
    with pytest.raises(UnsafeFileError, match="JOBGATE_PORT"):
        load_settings(argv, environ={})
    secret.chmod(0o400)
    load_settings(argv, environ={})


def test_no_files_no_check() -> None:
    assert load_settings([], environ={}).port == 7777


def test_command_says_why(config: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config.chmod(0o666)
    assert main(["config", "--config", str(config)]) == 2
    err = capsys.readouterr().err
    assert "others may write it (mode 0666)" in err
    assert "chmod 600" in err and "--dev" in err
