# Configuration

Every setting can come from a TOML file, an environment variable or the
command line. The highest wins:

1. the command line: `jobgate serve --port 8443`;
2. environment variables, `JOBGATE_` and the name: `JOBGATE_PORT=8443`;
3. [secret files](#secrets), one per setting;
4. the TOML file of `--config FILE` (or `JOBGATE_CONFIG`);
5. the defaults.

The [settings reference](settings.md) lists every setting with all three
names. `jobgate serve --help` lists them too, and `jobgate config --config
FILE` prints the settings in effect, secrets masked.

## Start with `jobgate init`

`jobgate init` writes a configuration file with every setting described:
what you pass as values, everything else commented out with its default.
It checks the result before writing, writes it readable only by you, and
never overwrites a file unless you add `--force`.

```console
jobgate init -o /etc/jobgate/jobgate.toml \
  --mode multi-user --allowed-group hpc \
  --public-url https://jobgate.example.org \
  --provider dkrz \
  --discovery-url https://kc.example.org/realms/dkrz/.well-known/openid-configuration \
  --client-id jobgate \
  --caller freva --caller-client freva
```

```text
Wrote /etc/jobgate/jobgate.toml (only you can read it).

The server token of caller 'freva', shown this once (the file holds only its hash):

  jgc_aTnxUb-tQuq5rNKo-cXsadhOriL9OHN4JmMtRnTpPQI

Set the provider's client secret as JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET, in the environment or as a secret file.
```

Give the caller token to the calling service (freva-rest); it's never
stored. `jobgate init --help` lists every option: listener and TLS
(`--host`, `--port`, `--tls-cert`, `--tls-key`, `--behind-proxy`), the
database, the scheduler (`--scheduler pbs`), the default queue and account,
the provider and the caller.
`-o -` prints the file instead.

## Who may read the files

The configuration file and the secret files hold secrets, so `jobgate
serve`, `migrate` and `config` refuse to read one that others may read:

| Mode | Owner | |
|---|---|---|
| `0600`, `0400` | the service's user | read |
| `0640`, `0440` | root, group the service's | read: the service can read it but not change it |
| anything others may read, or the group may write | | refused |
| `0640` | anyone but root | refused |

```text
jobgate: /etc/jobgate/jobgate.toml: others may read it (mode 0644). It may hold secrets: chmod 600 it, or 640 with root as its owner (--dev skips this check, for development only).
```

`jobgate init` writes `0600`. Files from systemd's `LoadCredential=` are
`0400` and the service's. `--dev` skips the check, for development
checkouts, where git leaves every file readable to all.

## Three ways to give a setting

The same settings, three ways. Nested settings are dotted in TOML and on
the command line, and joined with `__` in environment variables. Named
tables (`providers`, `callers`) take JSON on the command line.

=== "TOML file"

    ```toml
    port = 8443
    public_url = "https://jobgate.example.org"

    [scheduler]
    type = "pbs"
    account = "ab1234"
    queues = ["compute", "shared"]

    [providers.dkrz]
    discovery_url = "https://kc.example.org/realms/dkrz/.well-known/openid-configuration"
    client_id = "jobgate"
    ```

    ```console
    jobgate serve --config /etc/jobgate/jobgate.toml
    ```

=== "Environment"

    ```console
    export JOBGATE_PORT=8443
    export JOBGATE_PUBLIC_URL=https://jobgate.example.org
    export JOBGATE_SCHEDULER__TYPE=pbs
    export JOBGATE_SCHEDULER__ACCOUNT=ab1234
    export JOBGATE_SCHEDULER__QUEUES='["compute", "shared"]'
    export JOBGATE_PROVIDERS__DKRZ__DISCOVERY_URL=https://kc.example.org/realms/dkrz/.well-known/openid-configuration
    export JOBGATE_PROVIDERS__DKRZ__CLIENT_ID=jobgate
    jobgate serve
    ```

    Lists and tables are JSON. One value of a named table can come from
    the environment while the rest is in the file: typically a secret.

=== "Command line"

    ```console
    jobgate serve --port 8443 \
      --public-url https://jobgate.example.org \
      --scheduler.type pbs \
      --scheduler.account ab1234 \
      --scheduler.queues '["compute", "shared"]' \
      --providers '{"dkrz": {"discovery_url": "https://kc.example.org/realms/dkrz/.well-known/openid-configuration", "client_id": "jobgate"}}'
    ```

    Handy to override one setting of a file for a test; for a service,
    use the file.

## Secrets

Two kinds of secret matter: the client secret of jobgate's client at each
identity provider, and the callers' server tokens.

**Server tokens never reach jobgate's configuration.** It keeps only their
SHA-256 (`token_sha256`), from `jobgate init --caller` or `jobgate
caller-token`. Several hashes per caller let you rotate a token without
downtime (see [Operations](operations.md#caller-tokens)).

**Client secrets don't belong in the TOML file.** Give them either way:

=== "Secret files (systemd credentials)"

    A file per secret, named like its environment variable, in a secrets
    directory: `--secrets-dir DIR`, or `JOBGATE_SECRETS_DIR`, or, when
    systemd starts jobgate with `LoadCredential=`, `$CREDENTIALS_DIRECTORY`.

    ```ini
    # in the unit: root keeps the file (0600); jobgate gets a private copy
    LoadCredential=JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET:/etc/jobgate/credentials/dkrz-client-secret
    ```

    A trailing newline in the file is ignored.

=== "Environment variable"

    ```console
    JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET=...
    ```

    In a systemd unit, from an `EnvironmentFile=` readable by root only.
    Environment variables are visible to the process's user in
    `/proc/<pid>/environ`; secret files aren't.

## A complete example

```toml
host = "127.0.0.1"                 # behind a reverse proxy on this host
port = 7777
public_url = "https://jobgate.example.org"
database_url = "postgresql+asyncpg://jobgate@db.example.org/jobgate"
mode = "multi-user"
# Every job's environment: fixed, whatever the user's shell or the submit
# host would give it.
job_environment = { PATH = "/opt/freva/bin:/usr/bin:/bin" }
audit_retention_days = 365         # unset: keep the audit log for ever

[multi_user]
allowed_groups = ["hpc-users"]
min_uid = 1000

# Where jobs go: see Schedulers for each scheduler's settings.
[scheduler]
type = "slurm"                     # or pbs, lsf, sge, flux
account = "bb1153"                 # the default; multi-user requests may name another
queue = "compute"                  # the default queue (on Slurm: partition)
queues = ["shared"]                # requests may also choose these
allowed_submit_options = ["qos", "constraint"]
# commands = {sbatch = "/opt/slurm/bin/sbatch"}   # where not at the usual place

# What jobs may run, by the name requests use: absolute paths on the nodes.
[programs.freva-client]
path = "/opt/freva/bin/freva-client"
args_prefix = ["plugin"]           # only `freva-client plugin ...`

# Services that may call jobgate.
[callers.freva]
token_sha256 = ["9c2b5783..."]     # from `jobgate caller-token --name freva`
clients = ["freva"]                # the azp of the user tokens freva sends
max_tokens_per_user = 20
programs = ["freva-client"]        # the default
environment = ["FREVA_RUN_TOKEN"]  # variables freva may set for its jobs

# Identity providers jobgate trusts.
[providers.dkrz]
discovery_url = "https://kc.example.org/realms/dkrz/.well-known/openid-configuration"
client_id = "jobgate"
# client_secret: a secret file or the environment, see above
user_claim = "preferred_username"
required_claims = { "realm_access.roles" = ["hpc-user"] }

[providers.ncar]
discovery_url = "https://login.microsoftonline.com/<tenant>/v2.0/.well-known/openid-configuration"
audience = "api://jobgate"
exchange = false                   # Entra ID: validate the token, no exchange
user_claim = "onprem_sam_account_name"
```

## What jobs may run

A caller can only make a user run what the configuration names. Requests
name a program, never a path:

- `[programs.<name>]` gives each program's absolute `path`, on the nodes
  the jobs run on, and optionally `args_prefix`, what its arguments must
  start with.
- Each caller's `programs` lists the names it may use; by default only
  `freva-client`, which must then be defined. Anything else, another
  caller's program, an absolute path, other arguments, is refused (403).
- `job_environment` is set for every job (it must hold `PATH`), and
  `job_unset_environment` is taken out of what the job inherits: by
  default the variables that make a program load other code (`LD_*`,
  `PYTHONPATH`, `BASH_ENV`, ...). A user's own `PATH`, from their shell
  profile or the submit host, doesn't reach the program.
- A caller's `environment` lists the variables its requests may set, such
  as a run token. jobgate refuses to start with one that decides what runs
  (`PATH`, `LD_*`, `PYTHON*`, `BASH_ENV`, ...), the scheduler's own
  (`SLURM_*`, `PBS_*`, ...) or one of `job_environment`.

This keeps a caller (or anyone with its token) from running anything but
its program as a user. It doesn't protect a job from its own user: the
job runs as them, and they can do with it what they can with any of their
processes. What a job reports back is the user's word.

For development, a caller's `allow_any_command = true` lets requests run
any program by absolute path; `jobgate serve` refuses it without `--dev`.

## Required claims

`required_claims` maps a claim, dotted for nested ones, to a value or a list
of values; the claim must hold every one of them. A list claim holds a value
if the value is in it, any other claim if it equals it:

```toml
required_claims = { "realm_access.roles" = ["hpc-user"], "ldap_federated" = true }
```

With `exchange = true` they are checked on the exchanged token, whose claims
jobgate's own client at the provider decides; the token a caller sends can
claim anything its own client is allowed to.

## Keycloak

For each provider with `exchange = true` (Keycloak 26.2 or later):

- jobgate's client (`client_id`) is confidential, with *Standard token
  exchange* on;
- every caller's client has an audience mapper that adds jobgate's client
  to its access tokens;
- jobgate's client has one too, for itself, so exchanged tokens carry the
  audience jobgate checks.

`dev-env/keycloak/import/jobgate-realm.json` in the repository is a realm
set up this way.

## Job states

jobgate keeps every job it submits, with the last state the scheduler
reported. A read answers from the database unless the state is older than
`job_refresh_seconds`; then jobgate asks the scheduler first. However often
callers poll, the scheduler hears at most one query per job and interval. A
job that ended with a reason (`COMPLETED`, `FAILED`, ...) is final and never
asked about again, so its outcome stays after the scheduler's accounting
has forgotten it.
