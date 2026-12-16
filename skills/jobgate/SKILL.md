---
name: jobgate
description: Submit, follow and cancel HPC jobs (Slurm, PBS, LSF, Grid Engine, Flux) for users through a jobgate gateway's HTTP API, as a calling service such as freva-rest. Use when code or a task talks to jobgate, gets gateway tokens, or builds job requests.
---

# Calling jobgate

jobgate is an HTTP API on an HPC submit host. A **caller** (a service, such
as freva-rest) asks it to run jobs **for its users**; jobgate runs them as
the user (multi-user mode) or under its own account (single-user mode).

The full guide, in one file: https://freva-org.github.io/jobgate/llms-full.txt
The live schema of a gateway: `GET <gateway>/api/docs/openapi.json`, and what
it offers: `GET <gateway>/.well-known/jobgate` (no credentials).

## Credentials: always two

Every `/api/v1/...` request carries:

1. `Jobgate-Caller-Token: jgc_...`: the caller's server token. A secret of
   the service, from its configuration; never a user's.
2. `Authorization: Bearer ...`: the user.
   - For `POST /api/v1/tokens` only: the user's access token from the
     identity provider, for the caller's own OIDC client (jobgate exchanges
     it).
   - For everything else: a **gateway token** (`jg_...`). Job endpoints
     accept nothing else.

## The flow

1. **Get a gateway token**, once per user session:

   ```sh
   curl -X POST "$JOBGATE/api/v1/tokens" \
     -H "Jobgate-Caller-Token: $CALLER_TOKEN" -H "Authorization: Bearer $USER_TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"label": "web session", "expires_at": "2027-01-31T12:00:00Z"}'
   ```

   The answer's `token` is shown **once**: store it (encrypted) with the
   session. Pass the user token's expiry as `expires_at`. A user may hold
   only a few per caller (409 when full: revoke one).

2. **Submit**:

   ```sh
   curl -X POST "$JOBGATE/api/v1/jobs" \
     -H "Jobgate-Caller-Token: $CALLER_TOKEN" -H "Authorization: Bearer $JG_TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"program": "freva-client", "args": ["plugin", "run", "pca"],
          "environment": {"FREVA_RUN_TOKEN": "frt_..."},
          "name": "freva-plugin", "cpus": 4, "mem": "8G", "time": "02:00:00",
          "workdir": "/work/ab1234/run-01"}'
   ```

   Keep the answer's `id` (jobgate's id, not the scheduler's).

3. **Follow**: `GET /api/v1/jobs/{id}` until `"final": true`. Poll freely;
   jobgate asks the scheduler at most every few seconds. `status` is
   `QUEUED`, `RUNNING`, `ENDED` or `UNKNOWN`; when it has ended, `outcome`
   is `completed`, `failed`, `cancelled`, `timeout` or `out_of_memory`.
   `GET /api/v1/jobs` lists the user's jobs through this caller.

4. **Cancel**: `DELETE /api/v1/jobs/{id}` (202). Cancelling an ended job
   does nothing.

5. **Log out**: `DELETE /api/v1/tokens/{token_id}` revokes a gateway token.

## Rules for job requests

- `program` is a **name** the gateway configured for this caller (by
  default only `freva-client`), never a path or a shell command. The
  gateway may require `args` to start a certain way (e.g. `plugin`).
- `args` are passed without a shell: no pipes, redirections or `$VARS`.
- `environment` may only set the variables the gateway allows this caller
  (e.g. `FREVA_RUN_TOKEN`); never `PATH`, `LD_*`, `PYTHON*`. Values end up
  in the scheduler's job record: send short-lived tokens good for one run.
- The job's `PATH` is the gateway's, not the user's.
- Unknown fields are refused. Only `program` is required; defaults:
  1 CPU, 1G, 30 minutes, the user's home as `workdir`.
- `queue` and `submit_options` must be among those `/.well-known/jobgate`
  lists; `account` only in multi-user mode.
- `output`/`error`: `%j` is the job's id on every scheduler but PBS. jobgate
  never reads job output: the job sends its results to the caller itself.

## Errors

Every error is JSON `{"status_code": ..., "detail": "..."}`; `detail` is
meant for a person and says what to fix.

| Status | Meaning | What to do |
|---|---|---|
| 400 | Request doesn't fit the schema or the gateway's rules | Fix the field `detail` names |
| 401 | Caller token, user token or gateway token missing or invalid | Check both headers; get a new gateway token if it expired or was revoked |
| 403 | Program, arguments or variable not allowed for this caller; or the user may not use the gateway | Don't retry; use an allowed program, or the user lacks the required role or account |
| 404 | No such job or token, or not this user's through this caller | Check the id and that the same caller is asking |
| 409 | The user holds too many gateway tokens through this caller | Revoke an old one |
| 502 | The scheduler refused or couldn't be reached | `detail` quotes the scheduler; retry later if it was unreachable |

Every token and job change, and every refusal, is in the gateway's audit
log, with the caller's name.
