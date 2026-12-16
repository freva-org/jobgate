"""The docs for AI agents: ``llms.txt`` and ``llms-full.txt``.

``llms.txt`` (the llmstxt.org convention) is a short index of the docs
with absolute links; ``llms-full.txt`` is the usage guide in one file: the
pages that matter, their links made absolute, and the job request's
fields from the OpenAPI schema. Both are built from the docs pages and
the code, so they can't drift: ``python -m jobgate.llmsdoc docs`` writes
them (``just docs`` does), and a test fails when they are stale.

The agent skill, ``skills/jobgate/SKILL.md``, is written by hand and
points here; ``just docs`` publishes it next to them.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Any

from .init import DOCS

#: The repository's docs folder (where `main` writes by default).
DOCS_DIR = Path(__file__).resolve().parents[2] / "docs"

#: Where the agent skill is published on the docs site.
SKILL_URL = f"{DOCS}skills/jobgate/SKILL.md"

#: Pages in ``llms-full.txt``, in order: what a caller needs, then what an
#: admin needs. Installation, web server and systemd are only linked.
FULL_PAGES = (
    "index.md",
    "http-api.md",
    "admin/configuration.md",
    "admin/multi-user.md",
    "admin/schedulers.md",
    "admin/operations.md",
)

#: ``llms.txt``: sections of (title, page, what it is for).
INDEX: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    (
        "Using jobgate (callers)",
        (
            (
                "Submitting jobs",
                "http-api.md",
                "credentials, gateway tokens, submitting, following and "
                "cancelling jobs, errors",
            ),
            (
                "API reference",
                "reference/index.html",
                "every endpoint and field (rendered OpenAPI)",
            ),
            (
                "OpenAPI schema",
                "reference/openapi.json",
                "the same, as JSON",
            ),
        ),
    ),
    (
        "Running jobgate (admins)",
        (
            ("Installation", "admin/install.md", "installing the package"),
            (
                "Configuration",
                "admin/configuration.md",
                "settings, secrets, what jobs may run, identity providers",
            ),
            (
                "Multi-user mode",
                "admin/multi-user.md",
                "running jobs as the user through sudo",
            ),
            ("Schedulers", "admin/schedulers.md", "Slurm, PBS, LSF, Grid Engine, Flux"),
            (
                "Operations",
                "admin/operations.md",
                "upgrades, tokens, database, audit log, logs and health",
            ),
            ("Settings reference", "admin/settings.md", "every setting, three ways"),
            ("Web server and TLS", "admin/webserver.md", "TLS, reverse proxies"),
            ("systemd", "admin/systemd.md", "the units"),
        ),
    ),
)

_LINK = re.compile(r"\]\((?!https?://|mailto:|#)([^)\s]+)\)")


def page_url(page: str) -> str:
    """Return the docs site's URL of *page* (``admin/settings.md``, ...)."""
    path = PurePosixPath(page)
    if path.suffix != ".md":
        return f"{DOCS}{path}"
    if path.name == "index.md":
        parent = str(path.parent)
        return DOCS if parent == "." else f"{DOCS}{parent}/"
    return f"{DOCS}{path.with_suffix('')}/"


def absolute_links(text: str, page: str) -> str:
    """Return *text* of *page* with its relative links made absolute."""
    base = PurePosixPath(page).parent

    def resolve(match: re.Match[str]) -> str:
        target, _, anchor = match.group(1).partition("#")
        parts: list[str] = []
        for part in (base / target).parts:
            if part == "..":
                if parts:
                    parts.pop()
            elif part != ".":
                parts.append(part)
        url = page_url("/".join(parts))
        return f"]({url}{'#' + anchor if anchor else ''})"

    return _LINK.sub(resolve, text)


def _type(schema: dict[str, Any]) -> str:
    choices = schema.get("anyOf") or schema.get("oneOf")
    if choices:
        kinds = [_type(s) for s in choices if s.get("type") != "null"]
        return " or ".join(kinds) + (" or null" if len(kinds) < len(choices) else "")
    kind = schema.get("type", "object")
    if kind == "array":
        return f"list of {_type(schema.get('items', {}))}"
    if kind == "object" and "additionalProperties" in schema:
        return f"map of {_type(schema['additionalProperties'])}"
    return str(kind)


def _cell(text: str) -> str:
    return " ".join(text.replace("|", "\\|").replace("``", "`").split())


def _default(name: str) -> str:
    """Return the default of the job request's field *name*, for the table."""
    import msgspec

    from .models import JobRequest

    for info in msgspec.structs.fields(JobRequest):
        if info.name == name:
            if info.required:
                return "required"
            value = (
                info.default_factory()
                if info.default is msgspec.NODEFAULT
                else info.default
            )
            return "unset" if value is None else f"`{json.dumps(value)}`"
    return ""


def job_request_table(document: dict[str, Any]) -> str:
    """Return the job request's fields from the OpenAPI *document*, as a table.

    Types and descriptions from the schema; defaults from the request's
    struct (the schema leaves out those of lists and maps).
    """
    schema = document["components"]["schemas"]["JobRequest"]
    lines = [
        "| Field | Type | Default | Meaning |",
        "|---|---|---|---|",
    ]
    for name, field in schema["properties"].items():
        default = _default(name)
        lines.append(
            f"| `{name}` | {_type(field)} | {default} | "
            f"{_cell(field.get('description', ''))} |"
        )
    return "\n".join(lines)


def llms_index() -> str:
    """Return ``llms.txt``."""
    lines = [
        "# jobgate",
        "",
        "> An HTTP API on an HPC submit host that submits, cancels and queries "
        "workload-manager jobs (Slurm, PBS, LSF, Grid Engine, Flux) on behalf "
        "of users. Services (callers, such as freva-rest) authenticate with a "
        "server token and act for users with gateway tokens.",
        "",
        "Every API request needs two credentials: the caller's token in the "
        "`Jobgate-Caller-Token` header and a gateway token as `Authorization: "
        "Bearer`. Jobs run only programs the gateway names, by name, with the "
        "arguments and environment variables it allows. A running gateway "
        "serves its own API reference at `/api/docs` and describes itself at "
        "`/.well-known/jobgate`.",
        "",
        f"- [The whole guide in one file]({DOCS}llms-full.txt): everything below "
        "that matters for using and running jobgate",
        f"- [Agent skill]({SKILL_URL}): how an agent calls jobgate, as a SKILL.md",
        "",
    ]
    for title, entries in INDEX:
        lines += [f"## {title}", ""]
        lines += [
            f"- [{name}]({page_url(page)}): {what}" for name, page, what in entries
        ]
        lines.append("")
    lines += [
        "## Optional",
        "",
        f"- [Python reference]({page_url('api.md')}): jobgate's modules",
        "- [Source](https://github.com/freva-org/jobgate)",
    ]
    return "\n".join(lines) + "\n"


def llms_full(docs: Path = DOCS_DIR) -> str:
    """Return ``llms-full.txt``, from the pages in *docs* and the code."""
    from .app import openapi_document

    lines = [
        "# jobgate: the whole guide",
        "",
        f"<!-- Built from the docs at {DOCS} by `python -m jobgate.llmsdoc`. -->",
        "",
        "> " + llms_index().split("\n> ", 1)[1].split("\n", 1)[0],
        "",
    ]
    for page in FULL_PAGES:
        text = (docs / page).read_text(encoding="utf-8").strip()
        lines += [
            "---",
            "",
            f"Source: {page_url(page)}",
            "",
            absolute_links(text, page),
            "",
        ]
        if page == "http-api.md":
            lines += [
                "### The job request, field by field (from the OpenAPI schema)",
                "",
                job_request_table(openapi_document()),
                "",
            ]
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    """Write ``llms.txt`` and ``llms-full.txt`` into the docs folder given."""
    args = sys.argv[1:] if argv is None else argv
    docs = Path(args[0]) if args else DOCS_DIR
    (docs / "llms.txt").write_text(llms_index(), encoding="utf-8")
    (docs / "llms-full.txt").write_text(llms_full(docs), encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
