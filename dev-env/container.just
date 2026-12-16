# Recipes that run INSIDE the dev container.
#
# The dev image sets JUST_JUSTFILE to this file and JUST_WORKING_DIRECTORY
# to the mounted checkout, so plain `just <recipe>` works in it. CI runs the
# same recipes straight on the runner, after `pip install -e ".[dev]"`:
#
#   just -f dev-env/container.just -d . test
#
# The host-side counterpart is the justfile in the repository root.

set shell := ["bash", "-euo", "pipefail", "-c"]
set positional-arguments

# The dev configs say port 9999; the front door's port is the developer's
# choice (JOBGATE_DEV_PORT), so the dev gateways get their addresses here.
# Only `jobgate serve` sees them: set on the containers, they would also
# reach every Settings() in the tests.
port := env("JOBGATE_DEV_PORT", "9999")
addresses := "JOBGATE_PUBLIC_URL=http://jobgate.localhost:" + port + " JOBGATE_PROVIDERS__DEV__DISCOVERY_URL=http://keycloak.localhost:" + port + "/realms/jobgate/.well-known/openid-configuration"

[private]
default:
    @just --justfile {{ justfile() }} --working-directory "$PWD" --list

# --- tests ------------------------------------------------------------------

# Run the tests: all of them with coverage, or `pytest ARGS` if given
[group('tests')]
test *args:
    #!/usr/bin/env bash
    set -euo pipefail
    if [ $# -gt 0 ]; then
      exec python -m pytest "$@"
    fi
    # Coverage must reach fail_under in pyproject.toml.
    python -m pytest -n auto --cov --cov-report=term \
      --cov-report=xml --cov-report=html:coverage_report --junitxml=report.xml

# --- services ---------------------------------------------------------------

# Run jobgate alone, single-user, with dev-env/jobgate.toml (no Slurm here)
[group('services')]
serve *args:
    exec env {{ addresses }} python -m jobgate serve --dev --config dev-env/jobgate.toml "$@"

# Run the tests against the real Keycloak of compose (`just up` first)
[group('services')]
test-keycloak *args:
    JOBGATE_TEST_KEYCLOAK=http://keycloak.localhost:${JOBGATE_DEV_PORT:-9999} python -m pytest tests/test_keycloak.py -v "$@"

# Run jobgate in multi-user mode, as the user jobgate in the Slurm container (what `just dev` starts)
[group('services')]
slurm-serve *args:
    exec env {{ addresses }} python -m jobgate serve --dev --config dev-env/jobgate-slurm.toml "$@"

# Run jobgate in multi-user mode, as the user jobgate in the PBS container
[group('services')]
pbs-serve *args:
    exec env {{ addresses }} python -m jobgate serve --dev --config dev-env/jobgate-pbs.toml "$@"

# Run the PBS end-to-end tests, as the user jobgate in the PBS container
[group('services')]
test-pbs *args:
    JOBGATE_TEST_PBS=1 python -m pytest -p no:cacheprovider tests/test_pbs.py -v "$@"

# Run the tests against the Slurm container, as the user jobgate in it (no pytest cache: the checkout isn't jobgate's)
[group('services')]
test-slurm *args:
    JOBGATE_TEST_SLURM=1 python -m pytest -p no:cacheprovider tests/test_slurm.py -v "$@"

# --- quality ----------------------------------------------------------------

# Check style, import order, formatting, docstrings, security and spelling
[group('quality')]
lint *files:
    #!/usr/bin/env bash
    set -euo pipefail
    [ $# -gt 0 ] || set -- src tests
    python -m ruff check "$@"
    python -m ruff format --check "$@"
    codespell --quiet-level=2 "$@"

# Apply ruff's fixes and formatting
[group('quality')]
fmt *files:
    #!/usr/bin/env bash
    set -euo pipefail
    [ $# -gt 0 ] || set -- src tests
    python -m ruff check --fix "$@"
    python -m ruff format "$@"

# Spell-check the docs
[group('quality')]
spell *files:
    #!/usr/bin/env bash
    set -euo pipefail
    [ $# -gt 0 ] || set -- docs README.md CONTRIBUTING.md
    codespell --quiet-level=2 "$@"

# Static type checking (mypy, strict)
[group('quality')]
types:
    python -m mypy

# Serve the docs, rebuilt on every change, at http://docs.localhost:<port> (the `docs` container of `just dev`)
[group('quality')]
docs-serve *args:
    python -m jobgate openapi --output docs/reference/openapi.json
    python -m jobgate.settingsdoc docs/admin/settings.md
    python -m jobgate.llmsdoc docs
    exec zensical serve --dev-addr 127.0.0.1:8000 --external-origin http://docs.localhost:${JOBGATE_DEV_PORT:-9999} "$@"

# Spell-check and build the docs into site/ (warnings fail the build)
[group('quality')]
docs: spell
    python -m jobgate openapi --output docs/reference/openapi.json
    python -m jobgate.settingsdoc docs/admin/settings.md
    python -m jobgate.llmsdoc docs
    zensical build --strict --clean
    install -D -m 0644 skills/jobgate/SKILL.md site/skills/jobgate/SKILL.md
