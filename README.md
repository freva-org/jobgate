# jobgate

Submit, cancel and query workload-manager jobs on behalf of users

[![CI](https://github.com/freva-org/jobgate/actions/workflows/ci.yaml/badge.svg)](https://github.com/freva-org/jobgate/actions/workflows/ci.yaml)
[![Docs](https://readthedocs.org/projects/jobgate/badge/?version=latest)](https://jobgate.readthedocs.io)

## Install

```console
python -m pip install jobgate
```

## Development

Everything runs through [`just`](https://just.systems), in containers: one
image per Python version, so you need just, docker or podman, and
[pre-commit](https://pre-commit.com) on the host, nothing else.

```console
just setup      # build the dev image, turn on the git hooks
just test       # the tests on Python $PY (default 3.13)
just check      # lint, types, docs and tests, as CI runs them
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for all recipes.
