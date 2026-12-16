# Submitting jobs

This page is for services that call jobgate, such as freva-rest: how to get
a token for a user, submit a job, follow it and cancel it. Every endpoint,
field and answer is in the [API reference](reference/index.html); a running
gateway serves the same reference at `/api/docs`.

jobgate never reads a job's output. Jobs write it to files on the cluster,
where the user (or your service) reads it.

## Credentials

Every request under `/api` carries two credentials.

| Header | What it is | Says |
|---|---|---|
| `Jobgate-Caller-Token: jgc_...` | your service's server token, from the gateway's operators | *which service* asks |
| `Authorization: Bearer ...` | the user's access token (only for `POST /api/v1/tokens`), otherwise the user's gateway token `jg_...` | *which user* it is for |

The user's access token must come from an identity provider the gateway
trusts, for one of your service's OIDC clients. The gateway checks it,
exchanges it where configured, and checks the user's claims. In
multi-user mode the user must also exist on the cluster, in one of the
allowed groups.

## 1. Get a gateway token, once per session

```sh
curl -X POST https://jobgate.example.org/api/v1/tokens \
  -H "Jobgate-Caller-Token: $CALLER_TOKEN" \
  -H "Authorization: Bearer $USER_ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"label": "web session", "expires_at": "2027-01-31T12:00:00Z"}'
```

```json
{
  "id": "3f9a1c2b7d4e8f60",
  "user": "jane",
  "issuer": "https://kc.example.org/realms/dkrz",
  "caller": "freva",
  "label": "web session",
  "created_at": "2027-01-04T09:00:00Z",
  "expires_at": "2027-01-31T12:00:00Z",
  "token": "jg_3f9a1c2b7d4e8f60_..."
}
```

- `token` is in this answer only. Keep it with the user's session; jobgate
  stores only its hash.
- `expires_at` is optional; pass the expiry of the user's session so both
  end together. The gateway caps it (`token_max_lifetime_days`).
- A user holds a limited number of tokens per service (409 beyond that).
  `DELETE /api/v1/tokens/{id}` revokes one, e.g. at logout.

## 2. Submit

```sh
curl -X POST https://jobgate.example.org/api/v1/jobs \
  -H "Jobgate-Caller-Token: $CALLER_TOKEN" \
  -H "Authorization: Bearer $JG_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "program": "freva-client",
        "args": ["plugin", "run", "pca", "--year", "2020"],
        "environment": {"FREVA_RUN_TOKEN": "frt_..."},
        "name": "freva-plugin",
        "cpus": 4,
        "mem": "8G",
        "time": "02:00:00",
        "queue": "compute",
        "workdir": "/work/ab1234/run-01",
        "output": "logs/%j.out"
      }'
```

The answer (201) is the job:

```json
{
  "id": "5d1e0c9a3b7f2e41",
  "scheduler": "slurm",
  "scheduler_job_id": "4711",
  "user": "jane",
  "caller": "freva",
  "name": "freva-plugin",
  "submitted_at": "2027-01-04T09:01:00Z",
  "status": "QUEUED",
  "reason": "SUBMITTED",
  "outcome": null,
  "updated_at": "2027-01-04T09:01:00Z",
  "ended_at": null,
  "final": false
}
```

### The request

Only `program` is required. The fields mean the same on every scheduler
(Slurm, PBS, LSF, Grid Engine, Flux); jobgate writes them as the
scheduler wants them.

| Field | Default | Meaning |
|---|---|---|
| `program` | (required) | The program, by name: one of those the gateway lets this caller run (by default only `freva-client`). jobgate runs it by its configured absolute path, never by a path in the request. |
| `args` | `[]` | Its arguments, as a list. Passed without a shell: no pipes, redirections or `$VARIABLES`. The gateway may require them to start a certain way, e.g. `plugin`. |
| `environment` | `{}` | Variables for the job, from those the gateway lets this caller set, e.g. a token the job reports with. Never `PATH` or anything else that decides what runs. |
| `name` | `jobgate` | The job's name in the scheduler: letters, digits, `.`, `_`, `-`; at most 64. |
| `cpus` | `1` | CPUs for the job. |
| `mem` | `1G` | Memory: a number with an optional unit `K`, `M`, `G` or `T`. |
| `time` | `00:30:00` | Wall-clock limit: minutes (`30`), `HH:MM:SS`, or `days-HH:MM:SS`. |
| `queue` | the gateway's | One of the queues the gateway offers (on Slurm: partitions). |
| `account` | the gateway's, or the user's default | The project to charge. Multi-user mode only; the scheduler checks the user may use it. |
| `workdir` | the user's home | Absolute directory the job runs in. |
| `output` | the scheduler's | File for stdout, absolute or relative to `workdir`. `%j` stands for the job's id, on every scheduler but PBS, which refuses it. |
| `error` | with stdout | File for stderr, like `output`. |
| `submit_options` | `{}` | Scheduler-specific options by name, as the scheduler spells them, e.g. `{"qos": "express"}` on Slurm or `{"P": "ab1234"}` on PBS; only those the gateway allows. |

Unknown fields are refused, so a typo doesn't go unnoticed. A program,
an argument start or a variable the caller may not use is refused with
403, and written to the gateway's audit log.

The job runs the program through `env`: with the gateway's `PATH` (and
whatever else it fixes), the request's variables, and without what makes a
program load other code (`LD_PRELOAD`, `PYTHONPATH`, ...). The scheduler's
own variables (`SLURM_JOB_ID`, `PBS_JOBID`, ...) stay.

!!! warning "Secrets in `environment`"
    A variable's value is part of the job's command: it ends up in the
    scheduler's record of the job, which the user and the scheduler's
    admins can read, and for a moment on the submit command line. Send
    tokens that are short-lived and good for this one run only.

### What a gateway offers

`GET /.well-known/jobgate` needs no credentials and says what requests may
choose:

```json
{
  "version": "2612.1.0",
  "mode": "multi-user",
  "caller_header": "Jobgate-Caller-Token",
  "providers": [
    {"name": "dkrz", "issuer": "https://kc.example.org/realms/dkrz", "audience": "jobgate"}
  ],
  "scheduler": {
    "type": "slurm",
    "default_queue": "compute",
    "queues": ["compute", "shared"],
    "submit_options": ["qos"],
    "account": "choosable"
  }
}
```

## 3. Follow the job

```sh
curl https://jobgate.example.org/api/v1/jobs/5d1e0c9a3b7f2e41 \
  -H "Jobgate-Caller-Token: $CALLER_TOKEN" -H "Authorization: Bearer $JG_TOKEN"
```

Poll until `final` is `true`.

| `status` | Means | `reason`, e.g. |
|---|---|---|
| `QUEUED` | waiting to start | `SUBMITTED`, `PENDING`, `HELD`, or why the scheduler hasn't started it |
| `RUNNING` | running | `RUNNING`, `COMPLETING` |
| `ENDED` | over, whatever the outcome | `COMPLETED`, `FAILED`, `CANCELLED`, `TIMEOUT`, `OUT_OF_MEMORY`, `NODE_FAIL` |
| `UNKNOWN` | the scheduler couldn't be asked | the last known state is kept |

`reason` is the scheduler's own word, so it differs between schedulers.
`outcome` says how an ended job ended in the same words everywhere:
`completed`, `failed`, `cancelled`, `timeout` or `out_of_memory`; null
while the job hasn't ended, or before the scheduler said how. Act on
`outcome`, show `reason`.

- Poll as often as suits you. jobgate asks the scheduler at most every
  `job_refresh_seconds` per job (10 s by default) and answers from its
  database in between; `updated_at` says when the scheduler last confirmed
  the state.
- A job can briefly be `ENDED` with an empty `reason`, when it ended before
  the scheduler's accounting recorded why. It isn't `final` yet: the reason
  follows within seconds.
- A `final` job is never asked about again, so its outcome stays available
  after the scheduler has forgotten the job.
- `GET /api/v1/jobs` lists the user's jobs through your service, newest
  first (`?limit=`, default 100).

## 4. Cancel

```sh
curl -X DELETE https://jobgate.example.org/api/v1/jobs/5d1e0c9a3b7f2e41 \
  -H "Jobgate-Caller-Token: $CALLER_TOKEN" -H "Authorization: Bearer $JG_TOKEN"
```

The answer (202) is the job's state right after; the scheduler may need a
moment to end it, so keep polling until `final`. Cancelling a job that has
ended does nothing.

## Errors

Every error answers with a JSON body; `detail` says what is wrong:

```json
{"status_code": 400, "detail": "queue: 'gpu' isn't offered here; choose from compute, shared"}
```

A request that doesn't fit the schema gets 400 with `extra` naming the
field:

```json
{
  "status_code": 400,
  "detail": "Validation failed for POST /api/v1/jobs",
  "extra": [{"message": "Expected `str` matching regex ...", "key": "mem", "source": "body"}]
}
```

| Status | When |
|---|---|
| 400 | The request doesn't fit the schema or the gateway's rules (queue, account, options, `%j` on PBS). |
| 401 | A credential is missing or not valid (also: an expired gateway token). |
| 403 | The user may not use the gateway: claims, system account, groups. |
| 404 | No such job or token, or not the user's through your service. |
| 409 | The user holds too many gateway tokens through your service. |
| 502 | The scheduler refused or couldn't be reached; `detail` has its message. |

Users only ever see their own jobs, and only those submitted through the
same service.
