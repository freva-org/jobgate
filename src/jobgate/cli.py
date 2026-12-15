"""The ``jobgate`` command.

::

    jobgate serve [--config FILE] [OPTIONS]    run the API
    jobgate migrate [--config FILE] [OPTIONS]  bring the database up to date
    jobgate config [--config FILE] [OPTIONS]   show the effective settings
    jobgate caller-token [--name NAME]         make a caller's server token

``jobgate serve --help`` lists every setting.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import os
import sys
from collections.abc import Sequence

from . import __version__
from .config import Settings, load_settings
from .db import create_engine, migrate
from .tokens import new_caller_token

COMMANDS = ("serve", "migrate", "config", "caller-token")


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
    )
    return 0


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
    try:
        settings = load_settings(rest, prog=f"jobgate {command}")
    except FileNotFoundError as exc:
        print(f"jobgate: {exc}", file=sys.stderr)
        return 2
    if command == "serve":
        return serve(settings)
    if command == "migrate":
        return run_migrations(settings)
    print(settings.model_dump_json(indent=2))
    return 0
