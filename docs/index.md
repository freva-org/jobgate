# jobgate

Submit, cancel and query workload-manager jobs on behalf of users.

jobgate runs on an HPC submit host. Services such as freva-rest (the
*callers*) ask it to run jobs for their users; it runs them as the user,
through sudo (multi-user mode), or under its own account (single-user
mode). It knows nothing about the callers: who a user is, only an identity
provider says.

!!! note "Status"
    Callers get gateway tokens for their users and submit, follow and
    cancel jobs with them, on Slurm or PBS (LSF, Grid Engine and Flux
    untested so far; see [Schedulers](admin/schedulers.md)). [Submitting jobs](http-api.md) shows
    how, step by step; the [API reference](reference/index.html) lists
    every field. A running gateway serves the same reference at
    `/api/docs`.

!!! tip "For AI agents"
    [llms.txt](llms.txt) indexes these docs, [llms-full.txt](llms-full.txt)
    is the guide in one file, and
    [the jobgate skill](https://freva-org.github.io/jobgate/skills/jobgate/SKILL.md)
    (`skills/jobgate/SKILL.md` in the repository) tells an agent how to call
    jobgate.

## How a caller gets a token for a user

Every request carries two credentials: the caller's **server token** in the
`Jobgate-Caller-Token` header, and a **user credential** as
`Authorization: Bearer ...`.

1. The user logs in at the caller. The caller's client is set up so that its
   tokens carry jobgate's client as audience.
2. The caller sends that token to jobgate:

    ```console
    curl -X POST https://jobgate.example.org/api/v1/tokens \
      -H "Jobgate-Caller-Token: $CALLER_TOKEN" \
      -H "Authorization: Bearer $USER_TOKEN" \
      -H "Content-Type: application/json" \
      -d '{"expires_at": "2027-03-31T00:00:00Z", "label": "API token 7"}'
    ```

3. jobgate checks the token (signature, issuer, audience, expiry), checks
   that it was issued to one of *this* caller's clients, and exchanges it at
   its identity provider for a token of jobgate's own client (RFC 8693). The
   exchanged token's claims must hold the provider's `required_claims` (for
   example a role only users with an LDAP account have) and a user name.
4. jobgate answers with a **gateway token** (`jg_<id>_<secret>`), shown this
   once. It is bound to the user and the caller, and only its hash is stored.

From then on the caller uses the gateway token, also when the user's login
has long expired (scripts, batch jobs):

```console
curl https://jobgate.example.org/api/v1/tokens \
  -H "Jobgate-Caller-Token: $CALLER_TOKEN" -H "Authorization: Bearer $GATEWAY_TOKEN"
curl -X DELETE https://jobgate.example.org/api/v1/tokens/<id> \
  -H "Jobgate-Caller-Token: $CALLER_TOKEN" -H "Authorization: Bearer $GATEWAY_TOKEN"
```

A leaked gateway token is useless without the caller's server token, and the
other way round.

| Endpoint | What |
|---|---|
| `GET /healthz` | Liveness |
| `GET /.well-known/jobgate` | Version, mode, trusted issuers |
| `POST /api/v1/tokens` | A gateway token for the user of an IdP token |
| `GET /api/v1/tokens` | The user's live tokens through this caller, without secrets |
| `DELETE /api/v1/tokens/{id}` | Revoke one of them |

Errors are JSON, `{"detail": "..."}`, with the HTTP status: 401 for missing
or invalid credentials, 403 for a token of another caller's client or
without the required claims, 409 when the user holds the most tokens a
caller allows.

## Run it

```console
jobgate caller-token --name freva      # a server token for a caller
jobgate serve --config /etc/jobgate/jobgate.toml
```

jobgate refuses to run as root and to serve plain HTTP on a non-loopback
address; give it a certificate (`tls_cert`, `tls_key`). See
[Configuration](admin/configuration.md).

## Try it locally

```console
just dev
```

starts Keycloak (realm `jobgate`, users `jane` and `joe`, password `secret`),
a one-node Slurm (or OpenPBS, `JOBGATE_DEV_SCHEDULER=pbs`), and jobgate
submitting to it in multi-user mode. `just try`
then logs in, exchanges the token, gets a gateway token and submits a job;
see `CONTRIBUTING.md`.
