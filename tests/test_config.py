"""Settings from a TOML file, the environment and the command line."""

from __future__ import annotations

import os
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from conftest import jobgate_variables, make_settings
from pydantic import ValidationError

from jobgate.config import DevOnlyError, load_settings, protected_env, split_config_arg

DIGEST = "a" * 64
TOML = f"""
port = 9000
host = "10.0.0.1"

[programs.freva-client]
path = "/opt/freva/bin/freva-client"

[callers.freva]
token_sha256 = ["{DIGEST}"]
clients = ["freva"]

[providers.dkrz]
discovery_url = "https://kc.example.org/realms/dkrz/.well-known/openid-configuration"
client_id = "jobgate"
"""


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "jobgate.toml"
    path.write_text(TOML)
    path.chmod(0o600)
    return path


def test_precedence(config_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBGATE_HOST", "10.0.0.2")
    monkeypatch.setenv("JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET", "from-env")
    settings = load_settings(["--config", str(config_file), "--port", "8443"])
    assert settings.port == 8443  # command line over the file
    assert settings.host == "10.0.0.2"  # environment over the file
    provider = settings.providers["dkrz"]
    assert provider.client_secret is not None
    assert provider.client_secret.get_secret_value() == "from-env"
    assert provider.client_id == "jobgate"  # the rest of the entry: from the file
    assert "from-env" not in settings.model_dump_json()


def test_config_file_from_the_environment(config_file: Path) -> None:
    path, rest = split_config_arg(["--port", "1"], {"JOBGATE_CONFIG": str(config_file)})
    assert path == config_file and rest == ["--port", "1"]
    assert load_settings([], environ={"JOBGATE_CONFIG": str(config_file)}).port == 9000


def test_missing_config_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_settings(["--config", str(tmp_path / "nope.toml")])


def test_defaults() -> None:
    settings = load_settings([], environ={})
    assert settings.host == "127.0.0.1" and settings.mode == "single-user"
    assert not settings.tls and settings.callers == {}


def test_expected_issuer_and_lookups() -> None:
    settings = make_settings()
    assert settings.caller_of_client("climateclaw") == "claw"
    assert settings.caller_of_client("nobody") is None
    found = settings.provider_for_issuer("https://kc.example.org/realms/main")
    assert found is not None and found[0] == "kc"
    assert settings.provider_for_issuer("https://elsewhere") is None


def test_issuer_from_discovery_url(config_file: Path) -> None:
    settings = load_settings(["--config", str(config_file)])
    assert (
        settings.providers["dkrz"].expected_issuer
        == "https://kc.example.org/realms/dkrz"
    )


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"tls_cert": "/x.pem"}, "tls_cert and tls_key"),
        ({"mode": "multi-user"}, "allowed_groups"),
        (
            {"callers": {"a": {"token_sha256": ["secret"], "clients": ["x"]}}},
            "not tokens",
        ),
        (
            {
                "callers": {
                    "a": {"token_sha256": [DIGEST], "clients": ["x"]},
                    "b": {"token_sha256": [DIGEST], "clients": ["x"]},
                }
            },
            "a client identifies one caller",
        ),
        ({"providers": {"p": {"issuer": "https://i"}}}, "discovery_url"),
        (
            {"providers": {"p": {"discovery_url": "https://i/x"}}},
            "exchange needs client_id",
        ),
        ({"port": 0}, "port"),
        ({"surprise": 1}, "surprise"),
        ({"programs": {"x": {"path": "bin/x"}}}, "absolute path"),
        (
            {
                "programs": {},
                "callers": {"a": {"token_sha256": [DIGEST], "clients": ["x"]}},
            },
            r"freva-client not in \[programs\]",
        ),
        (
            {
                "programs": {},
                "callers": {
                    "a": {"token_sha256": [DIGEST], "clients": ["x"], "programs": []}
                },
                "job_environment": {"LANG": "C"},
            },
            "job_environment needs PATH",
        ),
        ({"job_environment": {"PATH": "/bin", "1X": "y"}}, "no environment variable"),
        ({"job_unset_environment": ["A B"]}, "no environment variable"),
    ],
)
def test_invalid(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        make_settings(**overrides)


def caller(**values: Any) -> dict[str, Any]:
    """A caller ``a`` with *values*, for `make_settings`."""
    return {"a": {"token_sha256": [DIGEST], "clients": ["x"], **values}}


@pytest.mark.parametrize(
    "name",
    [
        "PATH",
        "path",
        "LD_PRELOAD",
        "PYTHONPATH",
        "BASH_ENV",
        "BASH_FUNC_x%%",
        "SLURM_JOB_ID",
        "PBS_O_WORKDIR",
        "TMPDIR",
        "NODE_OPTIONS",
    ],
)
def test_callers_may_never_set_what_decides_what_runs(name: str) -> None:
    assert protected_env(name)
    if name.isidentifier():
        with pytest.raises(ValidationError, match="may never set"):
            make_settings(callers=caller(programs=[], environment=[name]))


def test_callers_may_not_change_the_fixed_environment() -> None:
    with pytest.raises(ValidationError, match="set by job_environment"):
        make_settings(
            callers=caller(programs=[], environment=["LANG"]),
            job_environment={"PATH": "/bin", "LANG": "C.UTF-8"},
        )


def test_callers_may_set_their_own_variables() -> None:
    settings = make_settings(callers=caller(programs=[], environment=["RUN_TOKEN"]))
    assert settings.callers["a"].environment == ["RUN_TOKEN"]
    assert not protected_env("FREVA_RUN_TOKEN")


def test_by_default_callers_run_freva_client() -> None:
    settings = make_settings(
        callers=caller(), programs={"freva-client": {"path": "/x/freva-client"}}
    )
    assert settings.callers["a"].programs == ["freva-client"]
    assert settings.callers["a"].environment == []
    assert "PYTHONPATH" in settings.job_unset_environment


def test_any_command_only_with_dev(tmp_path: Path) -> None:
    path = tmp_path / "jobgate.toml"
    path.write_text(
        TOML.replace(
            'clients = ["freva"]', 'clients = ["freva"]\nallow_any_command = true'
        )
    )
    path.chmod(0o600)
    with pytest.raises(DevOnlyError, match="allow_any_command"):
        load_settings(["--config", str(path)])
    assert (
        load_settings(["--config", str(path), "--dev"])
        .callers["freva"]
        .allow_any_command
    )


def test_entra_without_exchange_needs_no_client() -> None:
    settings = make_settings(
        providers={"entra": {"discovery_url": "https://i/x", "exchange": False}}
    )
    assert settings.providers["entra"].client_id is None


def test_refresh_policy() -> None:
    policy = make_settings(
        job_refresh_seconds=2.5, job_reason_wait_seconds=0
    ).refresh_policy
    assert policy.interval == timedelta(seconds=2.5)
    assert policy.reason_wait == timedelta(0)
    with pytest.raises(ValidationError):
        make_settings(job_refresh_seconds=0)


@pytest.mark.parametrize(
    "name", ["jobgate.toml", "jobgate-slurm.toml", "jobgate-pbs.toml"]
)
def test_dev_configs_load(name: str) -> None:
    path = Path(__file__).parent.parent / "dev-env" / name
    # git keeps no modes: the dev configs are as others may read them.
    settings = load_settings(["--config", str(path), "--dev"])
    assert settings.callers["freva"].clients == ["freva"]
    if name == "jobgate-pbs.toml":
        assert settings.scheduler.type == "pbs" and settings.mode == "multi-user"
    if name == "jobgate-slurm.toml":
        assert settings.mode == "multi-user"
        assert settings.scheduler.allowed_submit_options == ["begin", "qos"]


# --- the tests' own environment ----------------------------------------------

DEV_COMPOSE = Path(__file__).parent.parent / "dev-env" / "compose.yaml"


def test_settings_from_the_environment_dont_reach_the_tests() -> None:
    """Whatever the shell or container running pytest sets, tests start clean.

    The dev containers once set half a provider, and every test failed.
    """
    assert jobgate_variables(os.environ) == []


def test_which_variables_are_kept_out() -> None:
    environ = {
        "JOBGATE_PROVIDERS__DEV__DISCOVERY_URL": "x",
        "jobgate_mode": "x",
        "CREDENTIALS_DIRECTORY": "x",
        "JOBGATE_TEST_SLURM": "1",
        "PATH": "/usr/bin",
    }
    assert jobgate_variables(environ) == [
        "JOBGATE_PROVIDERS__DEV__DISCOVERY_URL",
        "jobgate_mode",
        "CREDENTIALS_DIRECTORY",
    ]


def test_dev_containers_set_no_settings() -> None:
    """Only the serve recipes give the dev gateways their settings.

    On a container they would reach the tests run in it (`just test`).
    """
    setting = re.compile(r"^\s+(JOBGATE_\w+)\s*:", re.MULTILINE)
    found = setting.findall(DEV_COMPOSE.read_text(encoding="utf-8"))
    assert found, "the pattern no longer finds the dev variables"
    assert [name for name in found if not name.startswith("JOBGATE_DEV_")] == []
