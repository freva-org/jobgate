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
just docs            # build the docs into site/
just check           # lint, types, docs and tests, as CI runs them
just shell           # a shell in the dev image
just up / down       # start or stop the backing services
just dev             # the backing services plus the service, in the foreground
just logs [SERVICE]  # follow logs
just test-keycloak   # token exchange end to end, against the real Keycloak
just test-slurm      # submit and cancel through sudo, on a one-node Slurm
just slurm-shell     # a shell as the user jobgate in the Slurm container
```

`just dev` runs jobgate with `dev-env/jobgate.toml` against the Keycloak of
`dev-env/compose.yaml` (realm `jobgate`, users `jane` and `joe`, password
`secret`); the file shows how to get a token with curl.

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

## CI

CI runs the recipes of `dev-env/container.just` straight on the runner:

```console
python -m pip install -e ".[dev]"
just -f dev-env/container.just -d . test
```

The one required check is `ci-ok`, which passes when every other job did.

## Backing services

They are in `dev-env/compose.yaml`. Every service shares the network of the
`net` service, so inside any container, on the host and in CI they are all
on `localhost`. Publish their ports on `net`.

## Slurm

`dev-env/slurm/` adds a one-node Slurm (slurmctld, slurmd, slurmdbd with
MariaDB, munge) in the `slurm` profile of compose. The container is cluster and submit host at
once, like a login node: jobgate runs in it as the user `jobgate`, and a sudo
rule lets that user run `sbatch`, `squeue`, `scancel`, `sacct` and `scontrol`
as `jane` or `joe` (group `hpc`), and nothing as root.

- Accounting is on, as on a real cluster: `sacct` works, and only users with
  an association in the Slurm account `hpc` (jane, joe, jobgate) may submit.
  Slurm 23.11 and newer need slurmdbd anyway: without it the scheduler calls
  every job's account invalid, and jobs that don't start at submit time
  stay pending.
- The scheduler runs every 5 seconds instead of every minute.
- No cgroups, no privileges, so it runs under rootless podman. Jobs run as
  uids 1001 and 1002 inside the container; rootless podman needs subuids for
  that (`/etc/subuid`, on NixOS `users.users.<you>.autoSubUidGidRange`).
- The Slurm version is whatever Debian ships for the dev image's base.

`just test-slurm` runs `tests/test_slurm.py` as the user `jobgate` in the
container: it submits through reflow, with sudo as the executor's prefix, as
multi-user mode will. A job for jane runs as jane and completes; failures and
cancellations are reported as such; a job the scheduler starts later runs;
joe can't cancel jane's job; and jobgate can't become root. Arguments go to
pytest (`just test-slurm -k cancel`). Elsewhere these tests are skipped. CI
runs them as the `slurm` job.

## Releases

Bump `__version__` in `src/jobgate/__init__.py`, then `just
release` tags it. The tag runs CI and publishes to PyPI (trusted publishing:
add this repository as a trusted publisher on PyPI first).

## Template updates

The project was made from
[python-template](https://github.com/freva-org/python-template).
`copier update` takes in later changes of the template.
