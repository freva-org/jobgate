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

# Run jobgate with the dev settings (what `just dev` starts on the host)
[group('services')]
serve *args:
    exec python -m jobgate serve --config dev-env/jobgate.toml "$@"

# Run the tests against the real Keycloak of compose (`just up` first)
[group('services')]
test-keycloak *args:
    JOBGATE_TEST_KEYCLOAK=http://localhost:8080 python -m pytest tests/test_keycloak.py -v "$@"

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

# Spell-check and build the docs into site/ (warnings fail the build)
[group('quality')]
docs: spell
    zensical build --strict --clean
