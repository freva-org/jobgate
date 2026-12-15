# Settings reference

<!-- Written by `python -m jobgate.settingsdoc`: `just docs` keeps
     it current, a test fails when it isn't. Don't edit by hand. -->

Every setting can be given in the TOML file, as an environment
variable, or on the command line; the command line wins over the
environment, which wins over secret files and the TOML file.
Secrets also come from files named like their environment variable
(see [Configuration](configuration.md#secrets)).

## General

### `host`

Address to listen on.

| | |
|---|---|
| Type | string |
| Default | `"127.0.0.1"` |
| Environment | `JOBGATE_HOST` |
| Command line | `--host` |

### `port`

Port to listen on.

| | |
|---|---|
| Type | integer |
| Default | `7777` |
| Environment | `JOBGATE_PORT` |
| Command line | `--port` |

### `tls_cert`

TLS certificate (PEM, with the chain); with tls_key: serve HTTPS.

| | |
|---|---|
| Type | path | none |
| Default | unset |
| Environment | `JOBGATE_TLS_CERT` |
| Command line | `--tls-cert` |

### `tls_key`

TLS private key (PEM).

| | |
|---|---|
| Type | path | none |
| Default | unset |
| Environment | `JOBGATE_TLS_KEY` |
| Command line | `--tls-key` |

### `allow_plain_http`

Serve plain HTTP on a non-loopback address (behind a TLS proxy only).

| | |
|---|---|
| Type | boolean |
| Default | `false` |
| Environment | `JOBGATE_ALLOW_PLAIN_HTTP` |
| Command line | `--allow-plain-http` |

### `public_url`

The URL users reach the gateway at, e.g. `https://jobgate.example.org` or, behind a proxy that strips a path prefix, `https://services.example.org/jobgate`. The API docs show it and send their test requests there. Unset: the docs use the address each request came to (host and scheme from a trusted proxy's `X-Forwarded-*` headers), without a path prefix.

| | |
|---|---|
| Type | string | none |
| Default | unset |
| Environment | `JOBGATE_PUBLIC_URL` |
| Command line | `--public-url` |

### `forwarded_allow_ips`

Proxies whose `X-Forwarded-For` and `X-Forwarded-Proto` headers are believed (addresses or networks, or `*` for any). Only the reverse proxy in front of the gateway belongs here.

| | |
|---|---|
| Type | list of string |
| Default | `["127.0.0.1", "::1"]` |
| Environment | `JOBGATE_FORWARDED_ALLOW_IPS` |
| Command line | `--forwarded-allow-ips` |

### `allow_root`

Start as uid 0. Only for containers whose root is not the host's root, such as rootless podman; never on a real host.

| | |
|---|---|
| Type | boolean |
| Default | `false` |
| Environment | `JOBGATE_ALLOW_ROOT` |
| Command line | `--allow-root` |

### `database_url`

SQLAlchemy async URL; Postgres: postgresql+asyncpg://...

| | |
|---|---|
| Type | string |
| Default | `"sqlite+aiosqlite:///jobgate.db"` |
| Environment | `JOBGATE_DATABASE_URL` |
| Command line | `--database-url` |

### `migrate_on_start`

Bring the database schema up to date when the server starts.

| | |
|---|---|
| Type | boolean |
| Default | `true` |
| Environment | `JOBGATE_MIGRATE_ON_START` |
| Command line | `--migrate-on-start` |

### `mode`

single-user: jobs run as the gateway's own account; multi-user: as the user, through sudo.

| | |
|---|---|
| Type | "single-user" | "multi-user" |
| Default | `"single-user"` |
| Environment | `JOBGATE_MODE` |
| Command line | `--mode` |

### `openapi`

Serve the API docs at `/api/docs` and the OpenAPI schema at `/api/docs/openapi.json`.

| | |
|---|---|
| Type | boolean |
| Default | `true` |
| Environment | `JOBGATE_OPENAPI` |
| Command line | `--openapi` |

### `token_max_lifetime_days`

Gateway tokens expire after at most this many days.

| | |
|---|---|
| Type | integer |
| Default | `90` |
| Environment | `JOBGATE_TOKEN_MAX_LIFETIME_DAYS` |
| Command line | `--token-max-lifetime-days` |

### `job_refresh_seconds`

Ask the scheduler about an unfinished job at most this often; reads in between answer from the database.

| | |
|---|---|
| Type | number |
| Default | `10.0` |
| Environment | `JOBGATE_JOB_REFRESH_SECONDS` |
| Command line | `--job-refresh-seconds` |

### `job_reason_wait_seconds`

How long to keep asking about a job that ended before the scheduler's accounting said why.

| | |
|---|---|
| Type | number |
| Default | `600.0` |
| Environment | `JOBGATE_JOB_REASON_WAIT_SECONDS` |
| Command line | `--job-reason-wait-seconds` |

### `log_level`

Log level.

| | |
|---|---|
| Type | "critical" | "error" | "warning" | "info" | "debug" |
| Default | `"info"` |
| Environment | `JOBGATE_LOG_LEVEL` |
| Command line | `--log-level` |

## `[multi_user]`

### `multi_user.sudo`

The sudo binary; commands run as `sudo -n -u <user> -- ...`.

| | |
|---|---|
| Type | string |
| Default | `"/usr/bin/sudo"` |
| Environment | `JOBGATE_MULTI_USER__SUDO` |
| Command line | `--multi-user.sudo` |

### `multi_user.allowed_groups`

Users must be in one of these groups.

| | |
|---|---|
| Type | list of string |
| Default | `[]` |
| Environment | `JOBGATE_MULTI_USER__ALLOWED_GROUPS` |
| Command line | `--multi-user.allowed-groups` |

### `multi_user.min_uid`

Users must have at least this uid, so no system account is ever used.

| | |
|---|---|
| Type | integer |
| Default | `1000` |
| Environment | `JOBGATE_MULTI_USER__MIN_UID` |
| Command line | `--multi-user.min-uid` |

## `[scheduler]`

### `scheduler.type`

The scheduler. Slurm only, so far; reflow's other backends can follow.

| | |
|---|---|
| Type | "slurm" |
| Default | `"slurm"` |
| Environment | `JOBGATE_SCHEDULER__TYPE` |
| Command line | `--scheduler.type` |

### `scheduler.sbatch`

sbatch, by absolute path: in multi-user mode the sudo rule names it.

| | |
|---|---|
| Type | string |
| Default | `"/usr/bin/sbatch"` |
| Environment | `JOBGATE_SCHEDULER__SBATCH` |
| Command line | `--scheduler.sbatch` |

### `scheduler.scancel`

scancel, by absolute path.

| | |
|---|---|
| Type | string |
| Default | `"/usr/bin/scancel"` |
| Environment | `JOBGATE_SCHEDULER__SCANCEL` |
| Command line | `--scheduler.scancel` |

### `scheduler.sacct`

sacct, by absolute path.

| | |
|---|---|
| Type | string |
| Default | `"/usr/bin/sacct"` |
| Environment | `JOBGATE_SCHEDULER__SACCT` |
| Command line | `--scheduler.sacct` |

### `scheduler.squeue`

squeue, by absolute path.

| | |
|---|---|
| Type | string |
| Default | `"/usr/bin/squeue"` |
| Environment | `JOBGATE_SCHEDULER__SQUEUE` |
| Command line | `--scheduler.squeue` |

### `scheduler.account`

The account (project) jobs are charged to unless the request names one; empty: the user's default account. Only in multi-user mode may a request name another; the scheduler checks the user may use it.

| | |
|---|---|
| Type | string |
| Default | `""` |
| Environment | `JOBGATE_SCHEDULER__ACCOUNT` |
| Command line | `--scheduler.account` |

### `scheduler.partition`

The partition jobs go to unless the request names one; empty: the scheduler's default.

| | |
|---|---|
| Type | string |
| Default | `""` |
| Environment | `JOBGATE_SCHEDULER__PARTITION` |
| Command line | `--scheduler.partition` |

### `scheduler.partitions`

Partitions a request may choose, besides the default one.

| | |
|---|---|
| Type | list of string |
| Default | `[]` |
| Environment | `JOBGATE_SCHEDULER__PARTITIONS` |
| Command line | `--scheduler.partitions` |

### `scheduler.allowed_submit_options`

Scheduler-specific options requests may set, by long name without dashes, e.g. `["constraint", "qos"]`. Never account, partition, uid, gid, chdir, output, error, array or wrap: those are jobgate's.

| | |
|---|---|
| Type | list of string |
| Default | `[]` |
| Environment | `JOBGATE_SCHEDULER__ALLOWED_SUBMIT_OPTIONS` |
| Command line | `--scheduler.allowed-submit-options` |

### `scheduler.max_parallel_queries`

Scheduler commands jobgate runs at the same time, at most.

| | |
|---|---|
| Type | integer |
| Default | `4` |
| Environment | `JOBGATE_SCHEDULER__MAX_PARALLEL_QUERIES` |
| Command line | `--scheduler.max-parallel-queries` |

## `[callers.<name>]`

On the command line, `--callers` takes the
whole table as JSON.

### `callers.<name>.token_sha256`

SHA-256 hex digests of the caller's server tokens. Several allow rotating a token without downtime. `jobgate caller-token` makes a token and its digest; the token itself never goes in here.

| | |
|---|---|
| Type | list of string |
| Default | required |
| Environment | `JOBGATE_CALLERS__<NAME>__TOKEN_SHA256` |

### `callers.<name>.clients`

The caller's OIDC clients: user tokens it sends must have one of these as `azp`.

| | |
|---|---|
| Type | list of string |
| Default | required |
| Environment | `JOBGATE_CALLERS__<NAME>__CLIENTS` |

### `callers.<name>.max_tokens_per_user`

Live gateway tokens one user may hold through this caller.

| | |
|---|---|
| Type | integer |
| Default | `20` |
| Environment | `JOBGATE_CALLERS__<NAME>__MAX_TOKENS_PER_USER` |

## `[providers.<name>]`

On the command line, `--providers` takes the
whole table as JSON.

### `providers.<name>.discovery_url`

The provider's `.well-known/openid-configuration` URL.

| | |
|---|---|
| Type | string |
| Default | `""` |
| Environment | `JOBGATE_PROVIDERS__<NAME>__DISCOVERY_URL` |

### `providers.<name>.issuer`

Expected issuer; default: the discovery URL without its suffix.

| | |
|---|---|
| Type | string | none |
| Default | unset |
| Environment | `JOBGATE_PROVIDERS__<NAME>__ISSUER` |

### `providers.<name>.jwks_uri`

Key set URL, instead of the discovery document's.

| | |
|---|---|
| Type | string | none |
| Default | unset |
| Environment | `JOBGATE_PROVIDERS__<NAME>__JWKS_URI` |

### `providers.<name>.audience`

The audience (`aud`) tokens must have: the gateway's client.

| | |
|---|---|
| Type | string |
| Default | `"jobgate"` |
| Environment | `JOBGATE_PROVIDERS__<NAME>__AUDIENCE` |

### `providers.<name>.client_id`

The gateway's own client at this provider, to exchange tokens.

| | |
|---|---|
| Type | string | none |
| Default | unset |
| Environment | `JOBGATE_PROVIDERS__<NAME>__CLIENT_ID` |

### `providers.<name>.client_secret`

Its secret; set it with JOBGATE_PROVIDERS__<NAME>__CLIENT_SECRET.

| | |
|---|---|
| Type | secret string | none |
| Default | unset |
| Environment | `JOBGATE_PROVIDERS__<NAME>__CLIENT_SECRET` |

### `providers.<name>.exchange`

Exchange the user tokens callers send (Keycloak); off: only validate them (Entra ID).

| | |
|---|---|
| Type | boolean |
| Default | `true` |
| Environment | `JOBGATE_PROVIDERS__<NAME>__EXCHANGE` |

### `providers.<name>.user_claim`

The claim that holds the system user name.

| | |
|---|---|
| Type | string |
| Default | `"preferred_username"` |
| Environment | `JOBGATE_PROVIDERS__<NAME>__USER_CLAIM` |

### `providers.<name>.required_claims`

Claims a token must have before it gets a gateway token, such as a role only LDAP users have: `{"roles": ["hpc-user"]}`.

| | |
|---|---|
| Type | table |
| Default | `{}` |
| Environment | `JOBGATE_PROVIDERS__<NAME>__REQUIRED_CLAIMS` |
