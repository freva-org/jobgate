# Operations

## Upgrades

```console
/opt/jobgate/bin/pip install --upgrade jobgate     # or: uv pip install --upgrade ...
systemctl restart jobgate
```

jobgate brings its database schema up to date when it starts
(`migrate_on_start = true`). With several instances on one PostgreSQL
database, turn that off and migrate once, before restarting them:

```console
jobgate migrate --config /etc/jobgate/jobgate.toml
```

## Caller tokens

A caller (a service such as freva-rest) presents a server token with every
request; jobgate keeps only its SHA-256.

```console
jobgate caller-token --name freva
```

prints a new token, once, and the line for the configuration. To
**rotate** without downtime: add the new hash next to the old one
(`token_sha256 = ["old...", "new..."]`), restart, switch the caller to the
new token, then remove the old hash and restart again.

## Gateway tokens

Users' gateway tokens expire after at most `token_max_lifetime_days`; a
user holds at most `max_tokens_per_user` per caller. Callers revoke tokens
with `DELETE /api/v1/tokens/{id}`, e.g. at logout.

## Database

| | SQLite | PostgreSQL |
|---|---|---|
| For | one instance | one or several instances |
| `database_url` | `sqlite+aiosqlite:////var/lib/jobgate/jobgate.db` | `postgresql+asyncpg://jobgate@db.example.org/jobgate` |
| Install | nothing extra | `jobgate[postgres]` |
| Back up | `sqlite3 jobgate.db ".backup jobgate-backup.db"` | `pg_dump jobgate` |

A password in a PostgreSQL URL is percent-encoded (`@` is `%40`); keep it
out of the file, as `JOBGATE_DATABASE_URL` in the environment or a
[secret file](configuration.md#secrets).

The database holds the gateway tokens (hashes), the jobs jobgate
submitted with their last known state, and the audit log. Losing it logs every user out and
forgets the jobs' history; the jobs themselves keep running.

## Audit log

Every gateway token made or revoked, every job submitted or cancelled, and
every refusal of one, once the caller is known, is written to the `audit`
table and logged as `audit {...}`. An entry holds the time, the action
(`token.create`, `token.revoke`, `job.submit`, `job.cancel`), the outcome
(`ok`, `refused`, or `failed` when the scheduler refused), the caller, the
user (issuer and subject), the token or job and the scheduler's job id,
the client's address, and details: the program and its arguments, the
names (not the values) of the variables a request set, why something was
refused.

Requests without a valid caller token are turned away before anything is
looked at and not written down; scanners would fill the table.

Nothing in the API changes or deletes entries. Read them with:

```sh
jobgate audit --config /etc/jobgate/jobgate.toml --since 7d
jobgate audit --config ... --user jane --action job.submit --outcome refused
```

One JSON object per line, oldest first; `--limit N` the newest N (1000).
With `audit_retention_days` set, entries older than that are deleted once
a day while jobgate runs, at start, and with `jobgate audit --purge`.

## Logs and health

- Logs go to stderr: `journalctl -u jobgate`. Each submission and
  cancellation is logged with the user and the caller, and each audit
  entry as `audit {...}`; `log_level = "debug"` adds detail.
- `GET /healthz` answers `{"status": "ok"}` while the process runs: for
  the load balancer or the monitoring.
- `GET /.well-known/jobgate` shows the version, mode, public URL,
  providers and what job requests may choose.
- `jobgate config --config /etc/jobgate/jobgate.toml` prints the settings
  in effect, secrets masked.
