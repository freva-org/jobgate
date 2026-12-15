# Configuration

Every setting comes from a TOML file, an environment variable or a
command-line option; the highest wins:

1. command-line options: `jobgate serve --port 8443`;
2. environment variables, `JOBGATE_` and the name: `JOBGATE_PORT=8443`;
3. the TOML file of `--config` (or `JOBGATE_CONFIG`);
4. the defaults.

`jobgate serve --help` lists every setting; `jobgate config` prints the
settings in effect, secrets masked.

## An example

```toml
host = "0.0.0.0"
port = 8443
tls_cert = "/etc/jobgate/tls/fullchain.pem"
tls_key = "/etc/jobgate/tls/key.pem"
database_url = "postgresql+asyncpg://jobgate@db.example.org/jobgate"
mode = "multi-user"

[multi_user]
allowed_groups = ["hpc-users"]
min_uid = 1000

# Services that may call jobgate.
[callers.freva]
token_sha256 = ["9c2b5783..."]   # from `jobgate caller-token --name freva`
clients = ["freva"]              # the azp of the user tokens freva sends
max_tokens_per_user = 20

# Identity providers jobgate trusts.
[providers.dkrz]
discovery_url = "https://kc.example.org/realms/dkrz/.well-known/openid-configuration"
client_id = "jobgate"
# client_secret: from the environment, see below
user_claim = "preferred_username"
required_claims = { "realm_access.roles" = ["hpc-user"] }

[providers.ncar]
discovery_url = "https://login.microsoftonline.com/<tenant>/v2.0/.well-known/openid-configuration"
audience = "api://jobgate"
exchange = false                 # Entra ID: validate the token, no exchange
user_claim = "onprem_sam_account_name"
```

## Secrets

Callers and providers are named tables, so one value of one entry can come
from the environment. Keep secrets out of the file that way:

```console
JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET=...
```

The file never holds a caller's server token, only its SHA-256: several, to
rotate a token without downtime.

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

`dev-env/keycloak/import/jobgate-realm.json` is a realm set up this way.

## All settings

::: jobgate.config.Settings
    options:
      show_root_heading: false
      show_bases: false
      filters: ["!^_", "!^model_", "!^settings_customise_sources$"]

::: jobgate.config.CallerConfig
    options:
      show_bases: false
      heading_level: 3
      filters: ["!^_", "!^model_"]

::: jobgate.config.ProviderConfig
    options:
      show_bases: false
      heading_level: 3
      filters: ["!^_", "!^model_"]

::: jobgate.config.MultiUserConfig
    options:
      show_bases: false
      heading_level: 3
      filters: ["!^_", "!^model_"]
