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

### `job_environment`

Variables every job gets, whatever it inherits from the submitting process or the user's shell, and that no request can change.

| | |
|---|---|
| Type | table of string |
| Default | `{ "PATH" = "/usr/local/bin:/usr/bin:/bin" }` |
| Environment | `JOBGATE_JOB_ENVIRONMENT` |
| Command line | `--job-environment` |

### `job_unset_environment`

Variables every job leaves out of what it inherits: by default those that make a program load other code than its own (`LD_PRELOAD`, `PYTHONPATH`, ...). The scheduler's own (`SLURM_*`, ...) stay.

| | |
|---|---|
| Type | list of string |
| Default | `["LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONINSPECT", "BASH_ENV", "ENV", "PERL5LIB", "PERL5OPT"]` |
| Environment | `JOBGATE_JOB_UNSET_ENVIRONMENT` |
| Command line | `--job-unset-environment` |

### `audit_retention_days`

Delete audit entries older than this many days; unset: keep them.

| | |
|---|---|
| Type | integer | none |
| Default | unset |
| Environment | `JOBGATE_AUDIT_RETENTION_DAYS` |
| Command line | `--audit-retention-days` |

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

The scheduler: `slurm`, `pbs` (PBS Pro, OpenPBS), `lsf`, `sge` (Grid Engine) or `flux`.

| | |
|---|---|
| Type | "slurm" | "pbs" | "lsf" | "sge" | "flux" |
| Default | `"slurm"` |
| Environment | `JOBGATE_SCHEDULER__TYPE` |
| Command line | `--scheduler.type` |

### `scheduler.commands`

The scheduler's commands by absolute path, where they aren't at the usual place, e.g. `{qsub = "/opt/pbs/bin/qsub"}`. In multi-user mode the sudo rule names the same paths. Usual places: Slurm `/usr/bin/{sbatch,scancel,sacct,squeue}`; PBS `/opt/pbs/bin/{qsub,qdel,qstat}`; LSF `/usr/bin/{bsub,bkill,bjobs}`; Grid Engine `/usr/bin/{qsub,qdel,qstat,qacct}`; Flux `/usr/bin/flux`.

| | |
|---|---|
| Type | table of string |
| Default | `{}` |
| Environment | `JOBGATE_SCHEDULER__COMMANDS` |
| Command line | `--scheduler.commands` |

### `scheduler.account`

The account (project) jobs are charged to unless the request names one; empty: the user's default account. Only in multi-user mode may a request name another; the scheduler checks the user may use it.

| | |
|---|---|
| Type | string |
| Default | `""` |
| Environment | `JOBGATE_SCHEDULER__ACCOUNT` |
| Command line | `--scheduler.account` |

### `scheduler.queue`

The queue (on Slurm: partition) jobs go to unless the request names one; empty: the scheduler's default.

| | |
|---|---|
| Type | string |
| Default | `""` |
| Environment | `JOBGATE_SCHEDULER__QUEUE` |
| Command line | `--scheduler.queue` |

### `scheduler.queues`

Queues (on Slurm: partitions) a request may choose, besides the default one.

| | |
|---|---|
| Type | list of string |
| Default | `[]` |
| Environment | `JOBGATE_SCHEDULER__QUEUES` |
| Command line | `--scheduler.queues` |

### `scheduler.allowed_submit_options`

Scheduler-specific options requests may set, by name without dashes, as the scheduler spells them: e.g. `["constraint", "qos"]` on Slurm, `["P", "place"]` on PBS (a single letter is qsub's option, anything else a resource, `-l name=value`). Never those jobgate sets, nor those that change who the job runs as or what it runs: refused here with their name.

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

## `[programs.<name>]`

On the command line, `--programs` takes the
whole table as JSON.

### `programs.<name>.path`

Its absolute path, on the nodes the jobs run on. Requests name the program, never a path: nothing earlier in a user's `PATH` can stand in for it.

| | |
|---|---|
| Type | string |
| Default | required |
| Environment | `JOBGATE_PROGRAMS__<NAME>__PATH` |

### `programs.<name>.args_prefix`

What its arguments must start with, e.g. `["plugin"]`: then `freva-client plugin ...` may run, `freva-client databrowser ...` not.

| | |
|---|---|
| Type | list of string |
| Default | `[]` |
| Environment | `JOBGATE_PROGRAMS__<NAME>__ARGS_PREFIX` |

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

### `callers.<name>.programs`

The programs (names in `[programs]`) this caller may run as jobs.

| | |
|---|---|
| Type | list of string |
| Default | `["freva-client"]` |
| Environment | `JOBGATE_CALLERS__<NAME>__PROGRAMS` |

### `callers.<name>.environment`

Environment variables this caller's requests may set for a job, e.g. `["FREVA_RUN_TOKEN"]` for a token the job sends its output with. Never one that decides what runs (`PATH`, `LD_*`, `PYTHON*`, ...), nor the scheduler's own, nor one of `job_environment`.

| | |
|---|---|
| Type | list of string |
| Default | `[]` |
| Environment | `JOBGATE_CALLERS__<NAME>__ENVIRONMENT` |

### `callers.<name>.allow_any_command`

Let requests run any program, by absolute path, not only `programs`. Development only: `jobgate serve` refuses it without `--dev`.

| | |
|---|---|
| Type | boolean |
| Default | `false` |
| Environment | `JOBGATE_CALLERS__<NAME>__ALLOW_ANY_COMMAND` |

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
