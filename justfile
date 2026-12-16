# jobgate development.
#
#   just setup           build the dev image, turn on the git hooks
#   just test [ARGS]     the tests in a container on Python $PY
#   just check           lint, types, docs and tests, as CI runs them
#   just dev             everything: Keycloak, Slurm, jobgate submitting to it, live docs
#   just try             from a login to a finished job, while `just dev` runs
#   just token           a fresh gateway token: JG=$(just token --password secret)
#   just docs-serve      the docs, live, at http://docs.localhost:9999
#   just test-slurm      a one-node Slurm in a container, and submitting to it
#   just test-pbs        the same with a one-node OpenPBS
#   JOBGATE_DEV_SCHEDULER=pbs just dev   everything, with PBS instead of Slurm
#
# Everything but `release` runs in containers, one image per Python version
# with the dependencies installed into the image's own Python. The checkout
# is mounted, so edits apply without a rebuild; a change to pyproject.toml
# or dev-env/Containerfile gets a fresh image on the next run.
#
#   PY=3.12 just test                 another Python version
#   just test -k version              pytest arguments
#   COMPOSE=podman-compose just test  podman instead of docker
#
# The recipes that run inside the container live in dev-env/container.just
# (CI runs those straight on the runner); the ones here drive compose.

set shell := ["bash", "-euo", "pipefail", "-c"]
# Pass recipe arguments on as "$@", so quoting survives: just test -k "a and b"
set positional-arguments

compose := env("COMPOSE", "docker compose")
export PY := env("PY", "3.13")
export DEPS_HASH := `cat pyproject.toml dev-env/Containerfile | sha256sum | cut -c1-12`
export SLURM_HASH := `cat pyproject.toml dev-env/Containerfile dev-env/slurm/setup.sh dev-env/slurm/entrypoint.sh dev-env/slurm/slurm.conf.in dev-env/slurm/slurmdbd.conf | sha256sum | cut -c1-12`
export PBS_HASH := `cat pyproject.toml dev-env/Containerfile dev-env/pbs/build.sh dev-env/pbs/setup.sh dev-env/pbs/entrypoint.sh | sha256sum | cut -c1-12`
# The scheduler `just dev` and `just try` use: slurm or pbs.
scheduler := env("JOBGATE_DEV_SCHEDULER", "slurm")
versions := "3.11 3.12 3.13 3.14 3.15"
dc := compose + " -f dev-env/compose.yaml"
# Every profile, for the recipes that stop, list or remove everything.
dc_all := dc + " --profile dev --profile slurm --profile pbs"
engine := if compose =~ "podman" { "podman" } else { "docker" }

# Files the container writes into the checkout (coverage, reports, docs)
# should belong to you. Rootless podman maps container root to you anyway;
# docker needs to be told. DEV_AS_USER=0 turns it off (rootless docker).
as_user := env("DEV_AS_USER", if compose =~ "podman" { "0" } else { "1" })
user_flag := if as_user == "1" { " --user " + `id -u` + ":" + `id -g` } else { "" }
run := dc + " run --rm" + user_flag
# Lint, types and docs need no backing services; the tests do.
tools := run + " -T tools just"
tests := run + " -T dev just"
# Whom the long-running `docs` container runs as (see as_user).
export DEV_USER := if as_user == "1" { `id -u` + ":" + `id -g` } else { "0:0" }

[private]
default:
    @just --justfile {{ justfile() }} --list
    @echo
    @echo "  python  {{ PY }}  (PY=3.12 just ...; supported: {{ versions }})"

# Say clearly when docker or podman is not running (the git hooks need it too)
[private]
engine:
    @{{ engine }} info >/dev/null 2>&1 || { echo "{{ engine }} is not running: start it, or skip a git hook with --no-verify" >&2; exit 1; }

# --- setup ------------------------------------------------------------------

# Get going: build the dev image, turn on the git hooks
[group('setup')]
setup: build hooks

# Turn on the git hooks (pre-commit and pre-push, see .pre-commit-config.yaml)
[group('setup')]
hooks:
    #!/usr/bin/env bash
    set -euo pipefail
    if ! command -v pre-commit >/dev/null; then
      echo "pre-commit is not installed: pipx install pre-commit, or nix develop" >&2
      exit 1
    fi
    pre-commit install

# Turn the git hooks off again
[group('setup')]
hooks-off:
    pre-commit uninstall -t pre-commit -t pre-push

# --- the stack --------------------------------------------------------------

# Start the backing services in the background
[group('stack')]
up: engine
    {{ dc }} up -d --wait

# Everything: Keycloak, Slurm (or JOBGATE_DEV_SCHEDULER=pbs), jobgate submitting to it, live docs (Ctrl-C stops the last two)
[group('stack')]
dev *args: up
    {{ just_executable() }} --justfile {{ justfile() }} {{ scheduler }}-up
    DC="{{ dc }}" SCHEDULER="{{ scheduler }}" bash dev-env/dev.sh "$@"

# From a login at Keycloak to a finished job, while `just dev` runs: just try --password secret
[group('stack')]
try *args: engine
    {{ run }} dev python dev-env/try-jobgate.py "$@"

# A fresh gateway token, alone on stdout, while `just dev` runs: JG=$(just token --password secret)
[group('stack')]
token *args: engine
    {{ run }} -T dev python dev-env/try-jobgate.py --token-only "$@"

# jobgate alone, single-user, without Slurm: submitting fails (502); not with `just dev`, same port
[group('stack')]
serve *args: up
    {{ run }} dev just serve "$@"

# Stop everything
[group('stack')]
down:
    {{ dc_all }} down

# Show what is running
[group('stack')]
ps:
    {{ dc_all }} ps

# Follow logs, of everything or of some services: just logs net
[group('stack')]
logs *services:
    {{ dc_all }} logs -f "$@"

# Open a shell in the dev image, with the backing services on localhost
[group('stack')]
shell: engine up
    {{ run }} dev bash

# --- tests ------------------------------------------------------------------

# Run the tests on $PY: all with coverage, or `pytest ARGS`: just test -k version
[group('tests')]
test *args: engine up
    {{ tests }} test "$@"

# Run the tests against the real Keycloak: token exchange end to end
[group('tests')]
test-keycloak *args: engine up
    {{ tests }} test-keycloak "$@"

# Run the tests on every supported Python version, then list what failed
[group('tests')]
test-all *args: engine up
    #!/usr/bin/env bash
    set -uo pipefail
    failed=()
    for v in {{ versions }}; do
      echo "=== Python $v"
      PY=$v {{ just_executable() }} --justfile {{ justfile() }} test "$@" || failed+=("$v")
    done
    if [ ${#failed[@]} -gt 0 ]; then
      echo "failed on Python: ${failed[*]}" >&2
      exit 1
    fi
    echo "passed on Python: {{ versions }}"

# --- quality ----------------------------------------------------------------
#
# lint, fmt and spell take file names (the git hooks pass the staged ones);
# without any they check everything.

# Check style, import order, formatting, docstrings, security and spelling
[group('quality')]
lint *files: engine
    {{ tools }} lint "$@"

# Apply ruff's fixes and formatting
[group('quality')]
fmt *files: engine
    {{ tools }} fmt "$@"

# Spell-check the docs
[group('quality')]
spell *files: engine
    {{ tools }} spell "$@"

# Static type checking (mypy, strict)
[group('quality')]
types: engine
    {{ tools }} types

# Lint and types in one container start (the pre-push hook)
[group('quality')]
checks: engine
    {{ run }} -T tools bash -c "just lint && just types"

# Build the docs into site/
[group('quality')]
docs: engine
    {{ tools }} docs

# The docs, rebuilt on every change, at http://docs.localhost:<port> (Ctrl-C stops it)
[group('quality')]
docs-serve: up
    {{ run }} dev just docs-serve

# Lint, types, docs and tests, as CI runs them
[group('quality')]
check: checks docs test

# --- slurm ------------------------------------------------------------------
#
# A one-node Slurm that is also the submit host (dev-env/slurm/). jobgate runs
# in it as the user "jobgate"; jane and joe are the users it submits for.

# Start the Slurm container (built on first use) and wait until it takes jobs
[group('slurm')]
slurm-up: engine
    mkdir -p "${JOBGATE_DEV_OUTPUT:-/tmp/jobgate}"
    {{ dc }} --profile slurm up -d --wait slurm

# jobgate in multi-user mode in the Slurm container, without the docs (what `just dev` runs; not with it)
[group('slurm')]
slurm-serve *args: up slurm-up
    {{ dc }} --profile slurm exec -u jobgate slurm just slurm-serve "$@"

# A shell as the user jobgate in the Slurm container: sudo -u jane sbatch ...
[group('slurm')]
slurm-shell: slurm-up
    {{ dc }} --profile slurm exec -u jobgate slurm bash

# Submit through reflow as jobgate in multi-user mode: tests/test_slurm.py
[group('slurm')]
test-slurm *args: slurm-up
    {{ dc }} --profile slurm exec -T -u jobgate slurm just test-slurm "$@"

# --- pbs --------------------------------------------------------------------
#
# A one-node OpenPBS that is also the submit host (dev-env/pbs/), like the
# Slurm container: jobgate runs in it as "jobgate", for jane and joe.

# Start the PBS container (built on first use, from source: a few minutes) and wait until it takes jobs
[group('pbs')]
pbs-up: engine
    mkdir -p "${JOBGATE_DEV_OUTPUT:-/tmp/jobgate}"
    {{ dc }} --profile pbs up -d --wait pbs

# jobgate in multi-user mode in the PBS container, without the docs (not with `just dev`)
[group('pbs')]
pbs-serve *args: up pbs-up
    {{ dc }} --profile pbs exec -u jobgate pbs just pbs-serve "$@"

# A shell as the user jobgate in the PBS container: sudo -u jane qsub ...
[group('pbs')]
pbs-shell: pbs-up
    {{ dc }} --profile pbs exec -u jobgate pbs bash

# The jobs API on PBS, as jobgate in multi-user mode: tests/test_pbs.py
[group('pbs')]
test-pbs *args: pbs-up
    {{ dc }} --profile pbs exec -T -u jobgate pbs just test-pbs "$@"

# --- images -----------------------------------------------------------------

# Build the dev image for $PY (happens on first use anyway)
[group('images')]
build: engine
    {{ dc }} --profile dev build tools

# Rebuild the dev image for $PY from scratch, pulling the base image
[group('images')]
rebuild: engine
    {{ dc }} --profile dev build --pull --no-cache tools

# Stop everything and remove all dev images, for every Python version
[group('images')]
clean:
    #!/usr/bin/env bash
    set -euo pipefail
    {{ dc_all }} down
    images=$({{ engine }} images --format '{{{{.Repository}}:{{{{.Tag}}' | grep -E '^localhost/jobgate-(dev|slurm):' || true)
    [ -z "$images" ] || {{ engine }} rmi $images
    echo "dev images removed; 'just test' builds them again."

# --- release ----------------------------------------------------------------

# Tag a release (runs on the host, needs python3 and git)
[group('release')]
release:
    #!/usr/bin/env bash
    set -euo pipefail
    python3 -m pip install git-python requests packaging tomli
    curl -H 'Cache-Control: no-cache' -Ls -o bump.py \
      https://raw.githubusercontent.com/freva-org/freva-admin/main/release.py
    trap 'rm -f bump.py' EXIT
    python3 bump.py tag jobgate
