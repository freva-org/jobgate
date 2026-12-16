"""The API docs at /api/docs, and the schema in the project docs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import AppFactory, Harness

from jobgate.app import openapi_document
from jobgate.cli import main

DOCS_SCHEMA = Path(__file__).parent.parent / "docs" / "reference" / "openapi.json"


def without_version(document: dict[str, Any]) -> dict[str, Any]:
    return {**document, "info": {**document["info"], "version": "-"}}


def test_docs_schema_is_current() -> None:
    """docs/reference/openapi.json matches the code: `just docs` rewrites it."""
    written = json.loads(DOCS_SCHEMA.read_text(encoding="utf-8"))
    assert without_version(written) == without_version(openapi_document()), (
        "docs/reference/openapi.json is stale: run `just docs`"
    )


def test_cli_writes_the_schema(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "openapi.json"
    assert main(["openapi", "--output", str(out)]) == 0
    assert json.loads(out.read_text())["info"]["title"] == "jobgate"
    assert main(["openapi"]) == 0
    assert json.loads(capsys.readouterr().out)["info"]["title"] == "jobgate"


def test_docs_are_served(gw: Harness) -> None:
    page = gw.client.get("/api/docs")
    assert page.status_code == 200
    assert "@scalar/api-reference" in page.text
    assert "litestar" not in page.text.lower()
    schema = gw.client.get("/api/docs/openapi.json").json()
    assert schema["info"]["title"] == "jobgate"
    for gone in ("/schema", "/api/docs/swagger"):
        assert gw.client.get(gone).status_code == 404


def test_docs_can_be_turned_off(make_app: AppFactory) -> None:
    gw = make_app(openapi=False)
    assert gw.client.get("/api/docs").status_code == 404
    assert gw.client.get("/api/docs/openapi.json").status_code == 404


def test_every_api_route_names_its_credentials() -> None:
    paths = openapi_document()["paths"]
    for path, operations in paths.items():
        for method, operation in operations.items():
            if not path.startswith("/api/"):
                assert "security" not in operation, (method, path)
                continue
            [needs] = operation["security"]
            assert "callerToken" in needs, (method, path)
            expected = (
                "userToken"
                if path == "/api/v1/tokens" and method == "post"
                else "gatewayToken"
            )
            assert expected in needs, (method, path)
            assert "401" in operation["responses"], (method, path)


def test_job_request_schema() -> None:
    schema = openapi_document()["components"]["schemas"]["JobRequest"]
    assert schema["required"] == ["program"]
    assert list(schema["properties"]) == [
        "program",
        "args",
        "environment",
        "name",
        "cpus",
        "mem",
        "time",
        "queue",
        "account",
        "workdir",
        "output",
        "error",
        "submit_options",
    ]
    assert all(p.get("description") for p in schema["properties"].values())


def test_well_known_says_what_requests_may_choose(make_app: AppFactory) -> None:
    gw = make_app(
        scheduler={
            "queue": "compute",
            "queues": ["shared"],
            "allowed_submit_options": ["qos"],
        }
    )
    info = gw.client.get("/.well-known/jobgate").json()
    assert info["scheduler"] == {
        "type": "slurm",
        "default_queue": "compute",
        "queues": ["compute", "shared"],
        "submit_options": ["qos"],
        "account": "fixed",
    }


def test_errors_carry_their_status(gw: Harness) -> None:
    body = gw.client.get("/api/v1/jobs", headers=gw.caller()).json()
    assert body["status_code"] == 401
    assert body["detail"]


def test_schema_is_deterministic() -> None:
    """No generated examples: Litestar's are random, the docs would churn."""
    first, second = openapi_document(), openapi_document()
    assert first == second
    error = first["components"]["schemas"]["ErrorBody"]
    assert "examples" not in error  # only the fields' own examples


def test_schema_ignores_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """A half-set provider or an invalid mode in the environment: no matter."""
    expected = openapi_document()
    monkeypatch.setenv(
        "JOBGATE_PROVIDERS__DEV__DISCOVERY_URL",
        "http://keycloak.localhost:9999/realms/jobgate/.well-known/openid-configuration",
    )
    monkeypatch.setenv("JOBGATE_PUBLIC_URL", "http://jobgate.localhost:9999")
    monkeypatch.setenv("JOBGATE_MODE", "multi-user")  # invalid without groups
    assert openapi_document() == expected
