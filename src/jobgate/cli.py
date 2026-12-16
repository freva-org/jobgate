"""The ``jobgate`` command.

::

    jobgate init [OPTIONS]                     write a commented configuration file
    jobgate serve [--config FILE] [OPTIONS]    run the API
    jobgate migrate [--config FILE] [OPTIONS]  bring the database up to date
    jobgate config [--config FILE] [OPTIONS]   show the effective settings
    jobgate audit [--config FILE] [FILTERS]    show the audit log (JSON lines)
    jobgate caller-token [--name NAME]         make a caller's server token
    jobgate openapi [--output FILE]            write the OpenAPI schema (JSON)

``jobgate serve --help`` lists every setting; ``jobgate audit --help`` the
filters. serve, migrate, config and audit refuse a configuration or secrets
file that others may read; ``--dev`` lets it through, for development only.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import ipaddress
import json
import logging
import os
import shutil
import sys
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import __version__
from .audit import ACTIONS, AuditLog, entry_line
from .config import DevOnlyError, Settings, UnsafeFileError, load_settings
from .db import create_engine, migrate
from .init import Choices, check_config, render_config
from .schedulers import SCHEDULERS
from .tokens import new_caller_token

COMMANDS = ("init", "serve", "migrate", "config", "audit", "caller-token", "openapi")


def is_loopback(host: str) -> bool:
    """Whether *host* only accepts connections from this machine."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def listener_problems(settings: Settings, *, euid: int) -> list[str]:
    """Return why the server must not start as configured (empty: fine)."""
    problems: list[str] = []
    if euid == 0 and not settings.allow_root:
        problems.append(
            "jobgate does not run as root: run it as an unprivileged service "
            "account (multi-user mode uses sudo rules instead); in a container "
            "whose root is not the host's, set allow_root"
        )
    if (
        not settings.tls
        and not settings.allow_plain_http
        and not is_loopback(settings.host)
    ):
        problems.append(
            f"refusing plain HTTP on {settings.host}: give --tls-cert and "
            "--tls-key, or --allow-plain-http behind a TLS proxy"
        )
    for path in (settings.tls_cert, settings.tls_key):
        if path is not None and not path.is_file():
            problems.append(f"no such file: {path}")
    return problems


def serve(settings: Settings) -> int:
    """Run the API until interrupted."""
    import uvicorn

    from .app import create_app

    problems = listener_problems(settings, euid=os.geteuid())
    if problems:
        for problem in problems:
            print(f"jobgate: {problem}", file=sys.stderr)
        return 2
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        ssl_certfile=str(settings.tls_cert) if settings.tls_cert else None,
        ssl_keyfile=str(settings.tls_key) if settings.tls_key else None,
        log_level=settings.log_level,
        server_header=False,
        # Scheme and client address from X-Forwarded-*, from these only.
        proxy_headers=True,
        forwarded_allow_ips=",".join(settings.forwarded_allow_ips),
        log_config=log_config(settings),
    )
    return 0


class PublicAddress(logging.Filter):
    """Say where users reach the gateway, where uvicorn says where it listens.

    Behind a proxy or in a container, the address uvicorn listens on
    (``127.0.0.1:7777``) is not the one to open; ``public_url`` is.
    """

    STARTED = "Uvicorn running on "

    def __init__(self, public_url: str, docs: bool = True) -> None:
        super().__init__()
        self.public_url = public_url
        self.docs = docs

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrite uvicorn's start message; let every other record pass."""
        if isinstance(record.msg, str) and record.msg.startswith(self.STARTED):
            listening = (
                record.getMessage()
                .removeprefix(self.STARTED)
                .removesuffix(" (Press CTRL+C to quit)")
            )
            docs = f" (API docs: {self.public_url}/api/docs)" if self.docs else ""
            record.msg = (
                "jobgate listening on %s, reached at %s%s (Press CTRL+C to quit)"
            )
            record.args = (listening, self.public_url, docs)
            # uvicorn's coloured variant of the old message would win.
            record.__dict__.pop("color_message", None)
        return True


def log_config(settings: Settings) -> dict[str, Any]:
    """Return uvicorn's logging configuration, saying where users reach us."""
    import uvicorn.config

    config: dict[str, Any] = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    if settings.public_url:
        config.setdefault("filters", {})["public_address"] = {
            "()": PublicAddress,
            "public_url": settings.public_url,
            "docs": settings.openapi,
        }
        config["loggers"]["uvicorn.error"]["filters"] = ["public_address"]
    return config


def run_migrations(settings: Settings) -> int:
    """Bring the database schema up to date."""

    async def run() -> None:
        engine = create_engine(settings.database_url)
        try:
            await migrate(engine)
        finally:
            await engine.dispose()

    asyncio.run(run())
    print("database is up to date")
    return 0


def parse_when(text: str, now: datetime) -> datetime:
    """Read a time for ``--since`` or ``--until``.

    ISO 8601 (without a time zone: UTC), or ``7d``, ``12h``, ``30m`` ago.
    """
    units = {"d": "days", "h": "hours", "m": "minutes"}
    if text[-1:] in units and text[:-1].isdigit():
        return now - timedelta(**{units[text[-1]]: int(text[:-1])})
    try:
        when = datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"{text!r}: give an ISO time (2026-12-01, 2026-12-01T12:00) or 7d, 12h, 30m"
        ) from exc
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def audit_parser(now: datetime) -> argparse.ArgumentParser:
    """Return the parser of ``jobgate audit``'s own options."""
    parser = argparse.ArgumentParser(
        prog="jobgate audit",
        description="Show the audit log, oldest first, one JSON object a line. "
        "Settings options (--config FILE, ...) as for serve.",
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="store_true")

    def when(text: str) -> datetime:
        return parse_when(text, now)

    parser.add_argument("--since", type=when, help="from then (ISO time, or 7d, 12h)")
    parser.add_argument("--until", type=when, help="before then")
    parser.add_argument("--user", help="only this user")
    parser.add_argument("--caller", help="only through this caller")
    parser.add_argument("--action", choices=ACTIONS, help="only this action")
    parser.add_argument(
        "--outcome", choices=("ok", "refused", "failed"), help="only this outcome"
    )
    parser.add_argument("--limit", type=int, default=1000, help="the newest N (1000)")
    parser.add_argument(
        "--purge",
        action="store_true",
        help="delete entries older than audit_retention_days first",
    )
    return parser


def show_audit(argv: Sequence[str], *, now: datetime | None = None) -> int:
    """Print audit entries that match the filters in *argv*."""
    now = now or datetime.now(UTC)
    parser = audit_parser(now)
    args, rest = parser.parse_known_args(list(argv))
    if args.help:
        parser.print_help()
        return 0
    try:
        settings = load_settings(rest, prog="jobgate audit")
    except (FileNotFoundError, UnsafeFileError, DevOnlyError) as exc:
        print(f"jobgate: {exc}", file=sys.stderr)
        return 2

    async def run() -> list[str]:
        engine = create_engine(settings.database_url)
        try:
            log = AuditLog(engine, retention_days=settings.audit_retention_days)
            if args.purge:
                removed = await log.purge(now)
                print(f"deleted {removed} old entries", file=sys.stderr)
            events = await log.entries(
                since=args.since,
                until=args.until,
                user=args.user,
                action=args.action,
                caller=args.caller,
                outcome=args.outcome,
                limit=args.limit,
            )
            return [entry_line(event) for event in events]
        finally:
            await engine.dispose()

    for line in asyncio.run(run()):
        print(line)
    return 0


def caller_token(argv: Sequence[str]) -> int:
    """Print a new caller server token and the line for the configuration."""
    parser = argparse.ArgumentParser(
        prog="jobgate caller-token",
        description="Make a server token for a caller (e.g. freva-rest).",
    )
    parser.add_argument("--name", default="NAME", help="the caller's name")
    args = parser.parse_args(list(argv))
    token, digest = new_caller_token()
    print("Give the caller this token (once; jobgate keeps only its hash):\n")
    print(f"  {token}\n")
    print("Add to jobgate's configuration:\n")
    print(f"  [callers.{args.name}]")
    print(f'  token_sha256 = ["{digest}"]')
    print('  clients = ["..."]  # the caller\'s OIDC client ids (azp)')
    return 0


def init_parser() -> argparse.ArgumentParser:
    """Return the parser of ``jobgate init``."""
    parser = argparse.ArgumentParser(
        prog="jobgate init",
        description="Write a configuration file with every setting described: "
        "the ones given here as values, the rest commented out with their "
        "defaults. Secrets never go in; set them as environment variables or "
        "secret files (systemd: LoadCredential=).",
    )
    out = parser.add_argument_group("the file")
    out.add_argument(
        "--output",
        "-o",
        default="jobgate.toml",
        help="where to write it; - for stdout (default: jobgate.toml)",
    )
    out.add_argument("--force", action="store_true", help="overwrite an existing file")
    server = parser.add_argument_group("the server")
    server.add_argument("--mode", choices=["single-user", "multi-user"])
    server.add_argument("--host")
    server.add_argument("--port", type=int)
    server.add_argument("--public-url", help="e.g. https://jobgate.example.org")
    server.add_argument("--tls-cert", help="certificate (PEM): serve HTTPS directly")
    server.add_argument("--tls-key", help="private key (PEM)")
    server.add_argument(
        "--behind-proxy",
        action="store_true",
        help="plain HTTP on --host for a TLS reverse proxy (allow_plain_http)",
    )
    server.add_argument(
        "--database-url", help="default: SQLite in the working directory"
    )
    jobs = parser.add_argument_group("jobs")
    jobs.add_argument(
        "--allowed-group",
        action="append",
        default=[],
        metavar="GROUP",
        help="multi-user mode: users must be in one of these groups (repeat)",
    )
    jobs.add_argument(
        "--scheduler",
        choices=sorted(SCHEDULERS),
        help="the workload manager (default: slurm)",
    )
    jobs.add_argument("--queue", help="the default queue (on Slurm: partition)")
    jobs.add_argument("--account", help="the default account")
    idp = parser.add_argument_group("identity provider")
    idp.add_argument("--provider", metavar="NAME", help="its name, e.g. dkrz")
    idp.add_argument("--discovery-url", help="its .well-known/openid-configuration URL")
    idp.add_argument("--client-id", help="the gateway's client at the provider")
    idp.add_argument(
        "--no-exchange",
        action="store_true",
        help="only validate user tokens, don't exchange them (Entra ID)",
    )
    caller = parser.add_argument_group("caller")
    caller.add_argument(
        "--caller",
        metavar="NAME",
        help="a calling service, e.g. freva: makes its server token too",
    )
    caller.add_argument(
        "--caller-client",
        action="append",
        default=[],
        metavar="CLIENT",
        help="the caller's OIDC client id (azp); repeat for several",
    )
    caller.add_argument(
        "--caller-env",
        action="append",
        default=[],
        metavar="NAME",
        help="an environment variable the caller may set for its jobs, e.g. "
        "FREVA_RUN_TOKEN; repeat for several",
    )
    caller.add_argument(
        "--freva-client",
        metavar="PATH",
        help="freva-client's absolute path on the nodes jobs run on (default: "
        "where it is here, else /usr/local/bin/freva-client)",
    )
    return parser


def init_choices(args: argparse.Namespace) -> tuple[Choices, str | None]:
    """Return what *args* chose, and the new caller token if one was made."""
    simple = {
        "mode": args.mode,
        "host": args.host,
        "port": args.port,
        "public_url": args.public_url,
        "tls_cert": args.tls_cert,
        "tls_key": args.tls_key,
        "database_url": args.database_url,
        "allow_plain_http": True if args.behind_proxy else None,
        "multi_user.allowed_groups": args.allowed_group or None,
        "scheduler.type": args.scheduler,
        "scheduler.queue": args.queue,
        "scheduler.account": args.account,
    }
    choices = Choices(values={k: v for k, v in simple.items() if v is not None})
    if args.provider or args.discovery_url or args.client_id:
        choices.provider = args.provider or "default"
        provider = {
            "discovery_url": args.discovery_url,
            "client_id": args.client_id,
            "exchange": False if args.no_exchange else None,
        }
        choices.provider_values = {k: v for k, v in provider.items() if v is not None}
    token = None
    if args.caller:
        token, digest = new_caller_token()
        choices.caller = args.caller
        choices.caller_values = {
            "token_sha256": [digest],
            "clients": args.caller_client or [args.caller],
        }
        if args.caller_env:
            choices.caller_values["environment"] = args.caller_env
    if args.caller or args.freva_client:
        # A caller runs freva-client by default: it must be defined.
        path = (
            args.freva_client
            or shutil.which("freva-client")
            or "/usr/local/bin/freva-client"
        )
        choices.programs = {"freva-client": {"path": path, "args_prefix": ["plugin"]}}
    return choices, token


def init(argv: Sequence[str]) -> int:
    """Write a commented configuration file (``jobgate init``)."""
    args = init_parser().parse_args(list(argv))
    if args.mode == "multi-user" and not args.allowed_group:
        print(
            "jobgate init: multi-user mode needs --allowed-group GROUP: the "
            "gateway acts only for users in these groups",
            file=sys.stderr,
        )
        return 2
    choices, token = init_choices(args)
    text = render_config(choices)
    try:
        check_config(text)
    except ValidationError as exc:
        for error in exc.errors():
            where = ".".join(str(p) for p in error["loc"]) or "settings"
            print(f"jobgate init: {where}: {error['msg']}", file=sys.stderr)
        return 2
    if args.output == "-":
        sys.stdout.write(text)
    else:
        path = Path(args.output)
        flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if args.force else os.O_EXCL)
        try:
            descriptor = os.open(path, flags, 0o600)
        except FileExistsError:
            print(
                f"jobgate init: {path} exists; --force overwrites it", file=sys.stderr
            )
            return 2
        except OSError as exc:
            print(f"jobgate init: can't write {path}: {exc.strerror}", file=sys.stderr)
            return 2
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(text)
        print(f"Wrote {path} (only you can read it).", file=sys.stderr)
    if token is not None:
        print(
            f"\nThe server token of caller {choices.caller!r}, shown this once "
            f"(the file holds only its hash):\n\n  {token}\n",
            file=sys.stderr,
        )
    if choices.provider:
        variable = f"JOBGATE_PROVIDERS__{choices.provider.upper()}__CLIENT_SECRET"
        print(
            f"Set the provider's client secret as {variable}, in the "
            "environment or as a secret file.",
            file=sys.stderr,
        )
    return 0


def write_openapi(argv: Sequence[str]) -> int:
    """Write the OpenAPI schema of the HTTP API, e.g. for the docs."""
    parser = argparse.ArgumentParser(
        prog="jobgate openapi",
        description="Write the OpenAPI schema of jobgate's HTTP API as JSON.",
    )
    parser.add_argument(
        "--output", "-o", type=Path, help="the file to write (default: stdout)"
    )
    args = parser.parse_args(list(argv))
    from .app import openapi_document  # the app pulls in a lot; only here

    text = json.dumps(openapi_document(), indent=2, ensure_ascii=False) + "\n"
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.write_text(text, encoding="utf-8")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``jobgate`` command."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if args else 2
    if args[0] == "--version":
        print(f"jobgate {__version__}")
        return 0
    command, rest = args[0], args[1:]
    if command not in COMMANDS:
        print(
            f"jobgate: unknown command {command!r}; one of {', '.join(COMMANDS)}",
            file=sys.stderr,
        )
        return 2
    if command == "caller-token":
        return caller_token(rest)
    if command == "init":
        return init(rest)
    if command == "openapi":
        return write_openapi(rest)
    if command == "audit":
        return show_audit(rest)
    try:
        settings = load_settings(rest, prog=f"jobgate {command}")
    except (FileNotFoundError, UnsafeFileError, DevOnlyError) as exc:
        print(f"jobgate: {exc}", file=sys.stderr)
        return 2
    if command == "serve":
        return serve(settings)
    if command == "migrate":
        return run_migrations(settings)
    print(settings.model_dump_json(indent=2))
    return 0
