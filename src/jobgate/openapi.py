"""The OpenAPI schema and its docs page (Scalar) at ``/api/docs``."""

from __future__ import annotations

from typing import Any

from litestar import Request
from litestar.openapi import OpenAPIConfig
from litestar.openapi.plugins import JsonRenderPlugin, ScalarRenderPlugin
from litestar.openapi.spec import Components, Reference, SecurityScheme, Tag

from .callers import CALLER_HEADER

DOCS_PATH = "/api/docs"

#: The gateway's address in the docs' examples, until a real one is known:
#: the served schema shows ``public_url``, or the address a request came to.
EXAMPLE_URL = "https://jobgate.example.org"

#: Scalar from jsdelivr, pinned to its major version.
SCALAR_JS = "https://cdn.jsdelivr.net/npm/@scalar/api-reference@1"

INTRODUCTION = f"""
jobgate submits, queries and cancels jobs on an HPC scheduler (Slurm) on
behalf of users, for services such as Freva. It never reads a job's output:
jobs write it to files on the cluster.

## Credentials

Every request under `/api` carries two:

- **`{CALLER_HEADER}`**: the server token of the calling service, given to
  it by the gateway's operators. It says *which service* is asking.
- **`Authorization: Bearer ...`**: *which user* it is for. To make a gateway
  token, the user's access token from the identity provider; for everything
  else, that gateway token (`jg_...`).

## Submitting a job, step by step

1. **Get a gateway token** for the user, once per session:
   `POST /api/v1/tokens` with the caller token and the user's access token.
   The answer's `token` is shown only once; keep it with the session.

   ```sh
   curl -X POST {EXAMPLE_URL}/api/v1/tokens \\
     -H "{CALLER_HEADER}: $CALLER_TOKEN" -H "Authorization: Bearer $USER_TOKEN" \\
     -H "Content-Type: application/json" -d '{{"label": "web session"}}'
   ```

2. **Submit**: `POST /api/v1/jobs` with the caller token and the gateway
   token. Only `program` is required: one of those the gateway lets the
   caller run, by name. Its arguments run without a shell.

   ```sh
   curl -X POST {EXAMPLE_URL}/api/v1/jobs \\
     -H "{CALLER_HEADER}: $CALLER_TOKEN" -H "Authorization: Bearer $JG_TOKEN" \\
     -H "Content-Type: application/json" \\
     -d '{{"program": "freva-client", "args": ["plugin", "run", "pca"],
          "environment": {{"FREVA_RUN_TOKEN": "frt_..."}},
          "name": "freva-plugin", "cpus": 4, "mem": "8G", "time": "02:00:00",
          "queue": "compute", "workdir": "/work/ab1234/run-01",
          "output": "logs/%j.out"}}'
   ```

   The answer is the job, with jobgate's `id`.

3. **Follow it**: `GET /api/v1/jobs/{{id}}` until `final` is true; `status`
   and `reason` say how it ended. Poll as often as you like: jobgate asks the
   scheduler at most every few seconds and answers from its database in
   between.

4. **Cancel**, if needed: `DELETE /api/v1/jobs/{{id}}`.

What a gateway offers (scheduler, queues, scheduler options, mode) is at
`GET /.well-known/jobgate`.

## Errors

Every error answers with a JSON body whose `detail` says what is wrong. A
request that doesn't fit the schema gets 400, with `extra` naming the field.
"""

SECURITY_SCHEMES: dict[str, SecurityScheme | Reference] = {
    "callerToken": SecurityScheme(
        type="apiKey",
        name=CALLER_HEADER,
        security_scheme_in="header",
        description="The calling service's server token.",
    ),
    "userToken": SecurityScheme(
        type="http",
        scheme="bearer",
        description="The user's access token from the identity provider "
        "(only to make a gateway token).",
    ),
    "gatewayToken": SecurityScheme(
        type="http",
        scheme="bearer",
        bearer_format="jg_...",
        description="The user's gateway token, from `POST /api/v1/tokens`.",
    ),
}

#: What jobs requests need: the caller token and a gateway token.
WITH_GATEWAY_TOKEN: list[dict[str, list[str]]] = [
    {"callerToken": [], "gatewayToken": []}
]
#: What making a gateway token needs: the caller token and the user's token.
WITH_USER_TOKEN: list[dict[str, list[str]]] = [{"callerToken": [], "userToken": []}]

TAGS = [
    Tag(name="Jobs", description="Submit, follow and cancel jobs."),
    Tag(
        name="Tokens",
        description="Gateway tokens: one per user session, for the jobs requests.",
    ),
    Tag(name="Service", description="About the gateway itself."),
]


def relative_schema_url(page_path: str) -> str:
    """Return the schema's URL relative to the docs page at *page_path*.

    Relative, so the page works behind a proxy that strips a path prefix:
    ``/api/docs`` links ``docs/openapi.json``, ``/api/docs/`` links
    ``openapi.json``.
    """
    if page_path.endswith("/"):
        return "openapi.json"
    return f"{page_path.rsplit('/', 1)[-1]}/openapi.json"


def base_url(request: Request[Any, Any, Any], public_url: str | None) -> str:
    """Return the URL users reach the gateway at, without a trailing slash.

    *public_url* if configured; else the address *request* came to (scheme
    and client from trusted ``X-Forwarded-*`` headers, host from ``Host``).
    """
    if public_url:
        return public_url
    return str(request.base_url).rstrip("/")


def for_deployment(schema: dict[str, Any], url: str) -> dict[str, Any]:
    """Return *schema* with *url* as its server and in its examples."""
    info = dict(schema["info"])
    info["description"] = info.get("description", "").replace(EXAMPLE_URL, url)
    return {**schema, "info": info, "servers": [{"url": url}]}


class ServedSchema(JsonRenderPlugin):
    """The JSON schema, with this deployment's URL as server and in examples."""

    def __init__(self, *, public_url: str | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.public_url = public_url

    def render(
        self, request: Request[Any, Any, Any], openapi_schema: dict[str, Any]
    ) -> bytes:
        """Return the schema for the URL *request* came to."""
        schema = for_deployment(openapi_schema, base_url(request, self.public_url))
        return self.render_json(request, schema)


class ScalarPage(ScalarRenderPlugin):
    """Scalar, plain: Litestar's plugin, without Litestar's colours and icon."""

    def render(
        self, request: Request[Any, Any, Any], openapi_schema: dict[str, Any]
    ) -> bytes:
        """Return the docs page."""
        title = openapi_schema["info"]["title"]
        schema_url = relative_schema_url(request.url.path)
        return f"""<!DOCTYPE html>
<html>
  <head>
    <title>{title} API</title>
    <meta charset="utf-8"/>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>body {{ margin: 0; padding: 0 }}</style>
  </head>
  <body>
    <noscript>The API docs need JavaScript.</noscript>
    <script id="api-reference" data-url="{schema_url}"></script>
    {self.render_options()}
    <script src="{self.js_url}" crossorigin></script>
  </body>
</html>
""".encode()


def openapi_config(version: str, public_url: str | None = None) -> OpenAPIConfig:
    """Return the OpenAPI configuration of jobgate *version*."""
    return OpenAPIConfig(
        title="jobgate",
        version=version,
        description=INTRODUCTION,
        use_handler_docstrings=True,
        tags=TAGS,
        components=Components(security_schemes=SECURITY_SCHEMES),
        path=DOCS_PATH,
        render_plugins=[
            ServedSchema(public_url=public_url),
            ScalarPage(
                path="/",
                js_url=SCALAR_JS,
                options={
                    "defaultHttpClient": {"targetKey": "shell", "clientKey": "curl"},
                    "hideDownloadButton": False,
                },
            ),
        ],
    )
