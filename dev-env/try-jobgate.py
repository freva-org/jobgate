"""The whole way from a login to a finished job, against the dev stack.

1. Log in as a user at the client ``freva-cli`` with py-oidc-auth-client:
   the device flow (open the address it prints, log in as jane / secret),
   or the password grant with ``--password``.
2. Exchange that token (RFC 8693) for one of the caller ``freva``, as
   freva-rest would on its side. Keycloak allows it because freva-cli's
   tokens carry freva as audience.
3. Trade the exchanged token at jobgate for a gateway token
   (``POST /api/v1/tokens``, with freva's caller token).
4. Submit a job with the gateway token (``POST /api/v1/jobs``) and follow
   it until it ends: a program the dev config allows, by name, and the
   variable FREVA_RUN_TOKEN, as freva-rest will send a run token. Its output
   lands in /tmp/jobgate in the scheduler's container, which is
   JOBGATE_DEV_OUTPUT (default /tmp/jobgate) on the host.

``--token-only`` stops after step 3 and prints the gateway token alone
(``just token``).

Run it with ``just try`` (in the dev container, where every address of the
stack resolves) while ``just dev`` runs. On the host it needs
py-oidc-auth-client and names like keycloak.localhost resolving to
127.0.0.1::

    uv run --with py-oidc-auth-client dev-env/try-jobgate.py --password secret
"""

# Dev values throughout (secrets, /tmp, http): S105, S106, S108, S310.
# ruff: noqa: S105, S106, S108, S310

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from py_oidc_auth_client import AuthError, Config, exchange
from py_oidc_auth_client.flows import LoginFlow

PORT = os.environ.get("JOBGATE_DEV_PORT", "9999")
CALLER_TOKEN = "jgc_dev-freva"  # dev-env/jobgate.toml


def claims(token: str) -> dict[str, Any]:
    """Return the payload of a JWT, unverified: only to show what is in it."""
    payload = token.split(".")[1]
    decoded: dict[str, Any] = json.loads(
        base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    )
    return decoded


def describe(token: str) -> str:
    """Say whose a token is and for which clients: the claims that matter here."""
    c = claims(token)
    aud = c.get("aud")
    return (
        f"user={c.get('preferred_username')} azp={c.get('azp')} "
        f"aud={','.join(aud) if isinstance(aud, list) else aud} "
        f"roles={','.join(c.get('realm_access', {}).get('roles', []))}"
    )


def call(method: str, url: str, headers: dict[str, str], body: Any = None) -> Any:
    """Send one JSON request; an error response ends the script with its detail."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method)
    for name, value in {**headers, "Content-Type": "application/json"}.items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        sys.exit(f"{method} {url}: {error.code} {detail}")


def password_login(issuer: str, user: str, password: str) -> str:
    """Log in at freva-cli with the password grant (dev only; the client has none)."""
    form = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": "freva-cli",
            "username": user,
            "password": password,
            "scope": "openid",
        }
    ).encode()
    discovery = f"{issuer}/.well-known/openid-configuration"
    with urllib.request.urlopen(discovery, timeout=30) as response:
        url: str = json.load(response)["token_endpoint"]
    try:
        with urllib.request.urlopen(url, data=form, timeout=30) as response:
            token: str = json.load(response)["access_token"]
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        sys.exit(f"login at freva-cli: {error.code} {detail}")
    return token


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--keycloak",
        default=f"http://keycloak.localhost:{PORT}/realms/jobgate",
        help="the realm's issuer (default: %(default)s)",
    )
    parser.add_argument(
        "--jobgate",
        default=f"http://jobgate.localhost:{PORT}",
        help="jobgate's address (default: %(default)s)",
    )
    parser.add_argument(
        "--user",
        default="jane",
        help="with --password: who logs in (default: %(default)s)",
    )
    parser.add_argument(
        "--password", help="log in with the password grant instead of the device flow"
    )
    parser.add_argument(
        "--token-only",
        action="store_true",
        help="stop after step 3 and print only the gateway token, on stdout "
        "(the rest goes to stderr): JG=$(just token --password secret)",
    )
    parser.add_argument(
        "--fresh",
        action="store_true",
        help="log in and exchange again, ignoring cached tokens",
    )
    parser.add_argument(
        "command",
        nargs="*",
        default=[
            "bash",
            "-c",
            "echo hello from $(id -un) on $(hostname), PATH=$PATH, "
            "run token ${FREVA_RUN_TOKEN:+received}; sleep 5",
        ],
        help="the job: a program the dev config allows (bash, sh, hostname, id, "
        "sleep, true, false), then its arguments (default: a greeting, then "
        "sleep 5)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """Go from a login to a finished job, saying what each step gave."""
    args = parse_args(argv)
    # With --token-only, stdout carries the token alone.
    out = sys.stderr if args.token_only else sys.stdout
    issuer = args.keycloak.rstrip("/")
    api = f"{args.jobgate.rstrip('/')}/api/v1"

    # 1. The user's own login, at freva-cli.
    subject: str | LoginFlow
    if args.password:
        subject = password_login(issuer, args.user, args.password)
        print(f"1 login     {describe(subject)}", file=out)
    else:
        subject = LoginFlow(config=Config.from_discovery(issuer, client_id="freva-cli"))
        print(
            "1 login     device flow at freva-cli: open the address below, log in",
            file=out,
        )

    # 2. freva exchanges it for a token of its own (RFC 8693).
    freva = Config.from_discovery(
        issuer, client_id="freva", client_secret="freva-secret"
    )
    try:
        exchanged = exchange(config=freva, subject=subject, force=args.fresh)
    except AuthError as error:
        sys.exit(f"exchange at freva: {error}")
    user_token = exchanged["access_token"]
    print(f"2 exchange  {describe(user_token)}", file=out)

    # 3. jobgate: the exchanged token for a gateway token.
    caller = {"Jobgate-Caller-Token": CALLER_TOKEN}
    new = call(
        "POST",
        f"{api}/tokens",
        {**caller, "Authorization": f"Bearer {user_token}"},
        {"label": "try-jobgate"},
    )
    print(
        f"3 gateway   token {new['id']} for {new['user']}, until {new['expires_at']}:\n"
        f"            {new['token']}",
        file=out,
    )
    if args.token_only:
        print(new["token"])
        return

    # 4. Submit, then follow the job until it ends. %j, the job's id, works in
    # file names on every scheduler but PBS.
    auth = {**caller, "Authorization": f"Bearer {new['token']}"}
    info = call("GET", f"{args.jobgate.rstrip('/')}/.well-known/jobgate", {})
    scheduler = info["scheduler"]["type"]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{new['user']}-{stamp}" if scheduler == "pbs" else f"{new['user']}-%j"
    job = call(
        "POST",
        f"{api}/jobs",
        auth,
        {
            "program": args.command[0],
            "args": args.command[1:],
            "environment": {"FREVA_RUN_TOKEN": f"frt_try-{stamp}"},
            "name": "try-jobgate",
            "workdir": "/tmp/jobgate",
            "output": f"/tmp/jobgate/{name}.out",
            "mem": "100M",
        },
    )
    job_id = job["scheduler_job_id"]
    print(f"4 submit    job {job['id']}, {scheduler} job {job_id}, as {job['user']}")
    seen = ""
    deadline = time.monotonic() + 300
    while True:
        reason = f" ({job['reason']})" if job.get("reason") else ""
        state = f"{job['status']}{reason}"
        if state != seen:
            print(f"  {time.strftime('%H:%M:%S')}  {state}")
            seen = state
        if job["final"]:
            break
        if time.monotonic() > deadline:
            sys.exit("the job did not end within 5 minutes")
        time.sleep(2)
        job = call("GET", f"{api}/jobs/{job['id']}", auth)
    folder = os.environ.get("JOBGATE_DEV_OUTPUT", "/tmp/jobgate")
    print(f"outcome:    {job.get('outcome')}")
    print(f"its output: {folder}/{name.replace('%j', job_id)}.out on the host")


if __name__ == "__main__":
    main()
