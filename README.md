# jobgate

Submit, cancel and query workload-manager jobs on behalf of users

[![CI](https://github.com/freva-org/jobgate/actions/workflows/ci.yaml/badge.svg)](https://github.com/freva-org/jobgate/actions/workflows/ci.yaml)
[![Docs](https://github.com/freva-org/jobgate/actions/workflows/docs.yaml/badge.svg)](https://freva-org.github.io/jobgate/)

A service on an HPC submit host: callers such as freva-rest ask it to run
jobs for their users, and it runs them as the user (through sudo) or under
its own account. Who a user is, only a trusted identity provider says:
callers send the user's token, jobgate exchanges it at the provider (RFC
8693) and hands out its own gateway token, bound to the user and the caller.

**Status:** gateway tokens work; submitting and managing jobs comes next.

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
