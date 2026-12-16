# Contributing

## What you need

[`just`](https://just.systems), docker or podman (with compose), and
[pre-commit](https://pre-commit.com). Python, the dependencies and all
tools live in the dev image; nothing is installed on your machine. On NixOS,
`nix develop` gives you a shell with all three.

## Recipes

```console
just                 # list everything
just setup           # build the dev image, turn on the git hooks
just test [ARGS]     # the tests on $PY; ARGS go to pytest: just test -k version
just test-all        # the tests on every supported Python (3.11, 3.12, 3.13, 3.14, 3.15)
just lint [FILES]    # ruff and codespell (everything without FILES)
just fmt [FILES]     # apply ruff's fixes and formatting
just types           # mypy, strict
just docs            # write the generated docs pages, build the docs into site/
just docs-serve      # the live docs alone, at http://docs.localhost:9999
just check           # lint, types, docs and tests, as CI runs them
just shell           # a shell in the dev image
just up / down       # start or stop the backing services
just dev             # everything: Keycloak, Slurm, jobgate submitting to it, live docs
just try             # from a login to a finished job, while `just dev` runs
just token           # a fresh gateway token, alone on stdout
just logs [SERVICE]  # follow logs
just test-keycloak   # token exchange end to end, against the real Keycloak
just test-slurm      # submit and cancel through sudo, on a one-node Slurm
just slurm-shell     # a shell as the user jobgate in the Slurm container
just slurm-serve     # jobgate in the Slurm container, without the docs
just test-pbs        # the jobs API on a one-node OpenPBS
just pbs-shell       # a shell as the user jobgate in the PBS container
just serve           # jobgate alone, single-user, without a scheduler
```

`just dev` starts everything there is to try: the backing services, the
Slurm container (built on first use, see [Slurm](#slurm)), the docs,
rebuilt on every change, in the container `docs`, and, in the foreground,
jobgate in multi-user mode as the user `jobgate` in the Slurm container
(with `dev-env/jobgate-slurm.toml`, against the Keycloak of
`dev-env/compose.yaml`: realm `jobgate`, users `jane` and `joe`, password
`secret`). It prints where each is; everything is reached through one
port, see [Backing services](#backing-services). One Ctrl-C stops jobgate
and the docs; `just down` the rest.

`JOBGATE_DEV_SCHEDULER=pbs just dev` does the same with the PBS container
(see [PBS](#pbs)) and `dev-env/jobgate-pbs.toml`; `just try` works with
either.

`just try`, in a second terminal, goes the whole way a caller's user goes,
with py-oidc-auth-client (`dev-env/try-jobgate.py`):

1. log in at the client `freva-cli`: the device flow (open the address it
   prints, log in as jane / secret), or the password grant with
   `just try --password secret`;
2. exchange that token for one of the caller `freva` (RFC 8693), as
   freva-rest would: `freva-cli`'s tokens carry `freva` as audience, and
   `freva` may exchange;
3. trade it at jobgate for a gateway token (`POST /api/v1/tokens`, caller
   token `jgc_dev-freva`);
4. submit a job (`POST /api/v1/jobs`) and follow it until it ends.

It prints the claims of each token and the job's states; `just try -- id`
submits `id` instead. The job writes to `/tmp/jobgate/jane-<slurm id>.out`.

`just token` stops after step 3 and prints the new gateway token alone, for
your own requests:

```console
JG=$(just token --password secret)
curl -H "Jobgate-Caller-Token: jgc_dev-freva" -H "Authorization: Bearer $JG" \
  http://jobgate.localhost:9999/api/v1/jobs
```

Each run mints a new token. The dev container starts afresh each time, so
the login isn't cached between runs: without `--password`, every run asks
for the device flow again. `dev-env/jobgate-slurm.toml` shows the same with curl.

`just serve` runs jobgate alone in single-user mode in the dev container
(`dev-env/jobgate.toml`), for when no scheduler image is wanted: tokens
work, submitting answers 502, as the dev container has no `sbatch`.

`PY=3.12 just test` runs on another Python version. `COMPOSE=podman-compose
just ...` uses podman instead of docker.

The dev image holds the dependencies only; the checkout is mounted, so edits
apply without a rebuild. Its tag carries a hash of `pyproject.toml` and the
`Containerfile`: a dependency change gets a fresh image on the next run.
`just rebuild` builds it from scratch, `just clean` removes them all.

## Git hooks

`just setup` (or `just hooks`) turns on the hooks in
`.pre-commit-config.yaml`:

- before a commit: formatting and lint on the staged files, types if code
  changed, spelling of staged docs;
- before a push: what CI runs (lint, types, docs, tests).

The hooks call the same `just` recipes, so they need docker or podman
running. Skip them once with `--no-verify`.

## API docs

The HTTP API documents itself: handler docstrings, the request and response
models in `src/jobgate/models.py` (descriptions, examples, constraints) and
`src/jobgate/openapi.py` (introduction, credentials) make up the OpenAPI
schema. A running gateway serves it with Scalar at `/api/docs`
(`openapi = false` turns that off). `just docs` writes it to
`docs/reference/openapi.json` for the project docs; a test fails when that
file is stale, so commit it with API changes.

## Docs and admin files

The docs are published on GitHub Pages
(<https://freva-org.github.io/jobgate/>): `.github/workflows/docs.yaml`
builds them on every push to `main` and pushes `site/` to the `gh-pages`
branch. Two pages are generated, and tests fail when they're stale:

- `docs/reference/openapi.json`, from the API (`jobgate openapi`);
- `docs/admin/settings.md`, from `jobgate.config.Settings`
  (`python -m jobgate.settingsdoc`).

`just docs` rewrites both; commit them with the change.

`contrib/` holds the systemd units and the sudoers rule the admin docs
include. `contrib/check.sh` verifies the units (any warning fails), keeps
their hardening scores, and checks the sudoers rule; CI runs it as the
`contrib` job. It needs `systemd-analyze` and `visudo`, and placeholders at
the units' `ExecStart` paths (see the job).

## CI

CI runs the recipes of `dev-env/container.just` straight on the runner:

```console
python -m pip install -e ".[dev]"
just -f dev-env/container.just -d . test
```

The one required check is `ci-ok`, which passes when every other job did.

## Backing services

They are in `dev-env/compose.yaml`. The stack publishes one port,
`JOBGATE_DEV_PORT` (default 9999), where Caddy routes by host name
(`dev-env/caddy/Caddyfile`):

| Address | What |
|---|---|
| <http://localhost:9999> | a page listing the services |
| <http://jobgate.localhost:9999> | jobgate (`just dev`, `just slurm-serve` or `just serve`), API docs at `/api/docs` |
| <http://keycloak.localhost:9999> | Keycloak, admin `keycloak` / `secret` |
| <http://docs.localhost:9999> | the docs, live (`just dev` or `just docs-serve`) |

Nothing else is published, so the stack runs next to other projects' dev
stacks, e.g. another Keycloak on 8080. If 9999 is taken too,
`JOBGATE_DEV_PORT=9998 just up` moves everything; the dev configs follow.

Browsers and curl send `*.localhost` to 127.0.0.1 by themselves. Every
service shares the network namespace of the `net` service and listens on
its own port on 127.0.0.1; `net`'s `extra_hosts` make the names resolve
inside the containers too. So each address, Keycloak's issuer included, is
the same in the browser, on the host and in the containers, and jobgate
runs behind a proxy just as in production (`public_url`, forwarded
headers).

To add a service: give it a port of its own, a block in the `Caddyfile`
and a name in `net`'s `extra_hosts`.

## Slurm

The `slurm` profile of compose adds a one-node Slurm (slurmctld, slurmd,
slurmdbd with MariaDB, munge): `ghcr.io/freva-org/freva-dev-slurm` from
[freva-service-config](https://github.com/freva-org/freva-service-config),
Rocky 9, plus jobgate's side (the `slurm` stage of `dev-env/Containerfile`,
`dev-env/cluster/setup.sh`). The container is cluster and submit host at
once, like a login node: jobgate runs in it as the user `jobgate`, and a sudo
rule lets that user run `sbatch`, `squeue`, `scancel`, `sacct` and `scontrol`
as `jane` or `joe` (group `hpc`), and nothing as root.

The base images come ready built, so nothing compiles here. Renovate bumps
their tags in `dev-env/Containerfile` and merges the bump once CI passes;
freva-service-config itself follows every Slurm and OpenPBS release and
rebuilds the images weekly. jobgate's Python comes from uv (Rocky's is too
old), in `/opt/jobgate`, first on `PATH`.

- Accounting is on, as on a real cluster: `sacct` works, and only users with
  an association in the Slurm account `hpc` (jane, joe, jobgate) may submit.
  Slurm 23.11 and newer need slurmdbd anyway: without it the scheduler calls
  every job's account invalid, and jobs that don't start at submit time
  stay pending.
- The scheduler runs every 5 seconds instead of every minute.
- No cgroups, no privileges, so it runs under rootless podman. Jobs run as
  uids 1001 and 1002 inside the container; rootless podman needs subuids for
  that (`/etc/subuid`, on NixOS `users.users.<you>.autoSubUidGidRange`).
- The Slurm version is the base image's tag.
- `/tmp/jobgate` in the container is a folder on the host,
  `JOBGATE_DEV_OUTPUT` (default `/tmp/jobgate`; `just slurm-up` creates
  it). Like `/tmp` (mode 1777), every user may write in it and nobody may
  touch another's files: point a job's `workdir` and `output` there to read
  them on the host. The files belong to the job's user (uid 1001 for jane;
  under rootless podman, one of your subuids), so removing them takes sudo,
  or `podman unshare rm`.

`just slurm-serve` runs jobgate as the user `jobgate` in the Slurm
container, in multi-user mode, with `dev-env/jobgate-slurm.toml` and the
Keycloak of `just up`; the file shows how to submit a job with curl. It
is what `just dev` runs, without the docs: jobgate behind
<http://jobgate.localhost:9999> (port 7777 inside), so not both at once.

`just test-slurm` runs `tests/test_slurm.py` as the user `jobgate` in the
container: it submits through reflow, with sudo as the executor's prefix, as
multi-user mode will. A job for jane runs as jane and completes; failures and
cancellations are reported as such; a job the scheduler starts later runs;
joe can't cancel jane's job; jobgate can't become root; and the jobs
API submits, reports and cancels jobs end to end (with the test suite's
identity provider, so without Keycloak). Arguments go to
pytest (`just test-slurm -k cancel`). Elsewhere these tests are skipped. CI
runs them as the `slurm` job.

## PBS

The `pbs` profile adds a one-node OpenPBS (server with its PostgreSQL,
scheduler, comm, MoM): `ghcr.io/freva-org/freva-dev-pbs`, likewise from
freva-service-config, set up like the Slurm container: cluster and submit
host at once, the users `jobgate`, `jane` and `joe`, and a sudo rule for
`qsub`, `qdel` and `qstat` in `/opt/pbs/bin`.

- PBS refuses a host name that resolves to a loopback address; the
  entrypoint names the container's own address in `/etc/hosts`.
- Job history is on (`job_history_enable`), so jobgate reads how finished
  jobs ended with `qstat -f -x`; the scheduler runs every 5 seconds.
- `/tmp/jobgate` is the same host folder as in the Slurm container. PBS
  writes `-o` and `-e` files readable by the job's user alone.

`just pbs-serve` runs jobgate in it with `dev-env/jobgate-pbs.toml`.
`just test-pbs` runs `tests/test_pbs.py` as `jobgate` in the container:
through the jobs API, a job for jane runs as jane in its `workdir` and
completes; failures, walltime and cancellation are reported with their
`outcome`; `%j` in a file name is refused; and allowed options reach
`qsub`. Elsewhere these tests are skipped. CI runs them as the `pbs` job.

No containers for LSF (not open source), Grid Engine or Flux yet: their
tests use recorded command output. A new one belongs in
freva-service-config, as `dev-<scheduler>`.

## Releases

Bump `__version__` in `src/jobgate/__init__.py`, then `just
release` tags it. The tag runs CI and publishes to PyPI (trusted publishing:
add this repository as a trusted publisher on PyPI first).

## Template updates

The project was made from
[python-template](https://github.com/freva-org/python-template).
`copier update` takes in later changes of the template.
