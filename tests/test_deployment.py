"""Running behind a proxy or on its own: public URL, redirect, secrets."""

from __future__ import annotations

import logging
import logging.config
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from conftest import AppFactory, make_settings
from pydantic import ValidationError

from jobgate.cli import PublicAddress, log_config, serve
from jobgate.config import load_settings
from jobgate.openapi import EXAMPLE_URL, relative_schema_url

# --- the public URL ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("https://jobgate.example.org", "https://jobgate.example.org"),
        ("https://jobgate.example.org/", "https://jobgate.example.org"),
        ("https://svc.example.org/jobgate/", "https://svc.example.org/jobgate"),
        ("http://localhost:7777", "http://localhost:7777"),
        ("", None),
    ],
)
def test_public_url_is_normalised(given: str, kept: str | None) -> None:
    assert make_settings(public_url=given).public_url == kept


@pytest.mark.parametrize(
    "bad",
    ["jobgate.example.org", "ftp://x.org", "https://x.org/?a=1", "https://x.org/#a"],
)
def test_public_url_must_be_a_plain_http_url(bad: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(public_url=bad)


def served_schema(gw: Any, **headers: str) -> dict[str, Any]:
    response = gw.client.get("/api/docs/openapi.json", headers=headers)
    assert response.status_code == 200
    schema: dict[str, Any] = response.json()
    return schema


def test_schema_names_the_public_url(make_app: AppFactory) -> None:
    gw = make_app(public_url="https://svc.example.org/jobgate")
    schema = served_schema(gw)
    assert schema["servers"] == [{"url": "https://svc.example.org/jobgate"}]
    description = schema["info"]["description"]
    assert "https://svc.example.org/jobgate/api/v1/jobs" in description
    assert EXAMPLE_URL not in description


def test_schema_falls_back_to_the_request(make_app: AppFactory) -> None:
    gw = make_app()
    schema = served_schema(gw, Host="gateway.internal:7777")
    assert schema["servers"] == [{"url": "http://gateway.internal:7777"}]
    assert "http://gateway.internal:7777/api/v1/tokens" in schema["info"]["description"]
    # Asked again from elsewhere: not cached.
    again = served_schema(gw, Host="other.internal")
    assert again["servers"] == [{"url": "http://other.internal"}]


def test_well_known_says_where_the_gateway_is(make_app: AppFactory) -> None:
    gw = make_app(public_url="https://jobgate.example.org")
    assert gw.client.get("/.well-known/jobgate").json()["url"] == (
        "https://jobgate.example.org"
    )


@pytest.mark.parametrize(
    ("page", "schema"),
    [
        ("/api/docs", "docs/openapi.json"),
        ("/api/docs/", "openapi.json"),
        ("/jobgate/api/docs", "docs/openapi.json"),
    ],
)
def test_docs_page_links_its_schema_relatively(page: str, schema: str) -> None:
    assert relative_schema_url(page) == schema


def test_docs_page_works_behind_a_prefix(make_app: AppFactory) -> None:
    page = make_app().client.get("/api/docs").text
    assert 'data-url="docs/openapi.json"' in page


# --- the root ---------------------------------------------------------------------


def test_root_redirects_to_the_docs(make_app: AppFactory) -> None:
    response = make_app().client.get("/", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "api/docs"  # relative: prefix-proof


def test_root_without_docs(make_app: AppFactory) -> None:
    response = make_app(openapi=False).client.get("/", follow_redirects=False)
    assert response.status_code == 404


# --- uvicorn ----------------------------------------------------------------------


def test_serve_trusts_only_the_configured_proxies() -> None:
    settings = make_settings(forwarded_allow_ips=["10.0.0.5", "192.168.1.0/24"])
    with patch("uvicorn.run") as run, patch("os.geteuid", return_value=1000):
        assert serve(settings) == 0
    kwargs = run.call_args.kwargs
    assert kwargs["proxy_headers"] is True
    assert kwargs["forwarded_allow_ips"] == "10.0.0.5,192.168.1.0/24"
    assert kwargs["server_header"] is False


def test_serve_speaks_tls_itself(tmp_path: Path) -> None:
    cert, key = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert.write_text("cert")
    key.write_text("key")
    settings = make_settings(host="0.0.0.0", tls_cert=cert, tls_key=key)
    with patch("uvicorn.run") as run, patch("os.geteuid", return_value=1000):
        assert serve(settings) == 0
    kwargs = run.call_args.kwargs
    assert (kwargs["ssl_certfile"], kwargs["ssl_keyfile"]) == (str(cert), str(key))


# --- secrets from files -------------------------------------------------------------

TOML = """
[providers.dkrz]
discovery_url = "https://kc.example.org/realms/dkrz/.well-known/openid-configuration"
client_id = "jobgate"
"""
SECRET_FILE = "JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET"


@pytest.fixture
def config_and_secrets(tmp_path: Path) -> tuple[Path, Path]:
    config = tmp_path / "jobgate.toml"
    config.write_text(TOML)
    config.chmod(0o600)
    secrets = tmp_path / "credentials"
    secrets.mkdir()
    (secrets / SECRET_FILE).write_text("from-a-file\n")
    (secrets / SECRET_FILE).chmod(0o400)  # as systemd's LoadCredential= leaves it
    return config, secrets


def secret_of(argv: list[str], environ: dict[str, str] | None = None) -> str:
    with patch.dict(os.environ, environ or {}, clear=False):
        settings = load_settings(argv, environ=environ or {})
    provider = settings.providers["dkrz"]
    assert provider.client_id == "jobgate"  # from the file, merged
    assert provider.client_secret is not None
    return provider.client_secret.get_secret_value()


def test_secret_from_secrets_dir(config_and_secrets: tuple[Path, Path]) -> None:
    config, secrets = config_and_secrets
    argv = ["--config", str(config), "--secrets-dir", str(secrets)]
    assert secret_of(argv) == "from-a-file"


@pytest.mark.parametrize("variable", ["JOBGATE_SECRETS_DIR", "CREDENTIALS_DIRECTORY"])
def test_secrets_dir_from_environment(
    config_and_secrets: tuple[Path, Path], variable: str
) -> None:
    config, secrets = config_and_secrets
    assert secret_of(["--config", str(config)], {variable: str(secrets)}) == (
        "from-a-file"
    )


def test_environment_beats_secret_files(config_and_secrets: tuple[Path, Path]) -> None:
    config, secrets = config_and_secrets
    environ = {SECRET_FILE: "from-the-environment"}
    argv = ["--config", str(config), "--secrets-dir", str(secrets)]
    assert secret_of(argv, environ) == "from-the-environment"


def test_missing_secrets_dir(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="secrets directory"):
        load_settings(["--secrets-dir", str(tmp_path / "nope")], environ={})


# --- the start message ------------------------------------------------------------


def started_record() -> logging.LogRecord:
    """The record uvicorn logs once it listens, colour variant included."""
    record = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1,
        "Uvicorn running on %s://%s:%d (Press CTRL+C to quit)",
        ("http", "127.0.0.1", 7777), None,
    )  # fmt: skip
    record.color_message = "Uvicorn running on \x1b[1m%s://%s:%d\x1b[0m (...)"
    return record


def test_start_message_names_the_public_url() -> None:
    record = started_record()
    assert PublicAddress("http://jobgate.localhost:9999").filter(record)
    assert record.getMessage() == (
        "jobgate listening on http://127.0.0.1:7777, reached at "
        "http://jobgate.localhost:9999 (API docs: http://jobgate.localhost:9999"
        "/api/docs) (Press CTRL+C to quit)"
    )
    assert not hasattr(record, "color_message")


def test_start_message_without_docs() -> None:
    record = started_record()
    PublicAddress("https://jobgate.example.org", docs=False).filter(record)
    assert "API docs" not in record.getMessage()


def test_other_records_pass_unchanged() -> None:
    record = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1, "Shutting down", None, None
    )
    assert PublicAddress("https://x.org").filter(record)
    assert record.getMessage() == "Shutting down"


def test_log_config_only_with_a_public_url() -> None:
    plain = log_config(make_settings())
    assert "filters" not in plain["loggers"]["uvicorn.error"]
    config = log_config(make_settings(public_url="https://jobgate.example.org"))
    assert config["loggers"]["uvicorn.error"]["filters"] == ["public_address"]
    logging.config.dictConfig(config)  # valid for logging
    [installed] = logging.getLogger("uvicorn.error").filters
    assert isinstance(installed, PublicAddress)
    assert installed.public_url == "https://jobgate.example.org"
    logging.getLogger("uvicorn.error").filters.clear()


def test_serve_passes_the_log_config() -> None:
    settings = make_settings(public_url="https://jobgate.example.org")
    with patch("uvicorn.run") as run, patch("os.geteuid", return_value=1000):
        assert serve(settings) == 0
    config = run.call_args.kwargs["log_config"]
    assert config["filters"]["public_address"]["public_url"] == (
        "https://jobgate.example.org"
    )
