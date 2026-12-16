#!/usr/bin/env bash
# Everything to try jobgate, in one go: what `just dev` runs on the host
# once the backing services and the scheduler are up (DC is the compose
# command, SCHEDULER the scheduler's container: slurm or pbs).
#
#   the docs     in the dev container `docs`, rebuilt on every change
#   jobgate      in the foreground, in multi-user mode, as the user jobgate
#                in the scheduler's container: it submits for real
#
# Ctrl-C stops jobgate and the docs; `just down` the rest.
set -euo pipefail
: "${DC:?set DC to the compose command, as the justfile does}"
read -ra dc <<<"$DC"
scheduler=${SCHEDULER:-slurm}
port=${JOBGATE_DEV_PORT:-9999}

"${dc[@]}" --profile dev up -d docs
"${dc[@]}" --profile dev logs -f docs &
logs=$!
cleanup() {
    kill "$logs" 2>/dev/null || true
    "${dc[@]}" --profile dev stop -t 2 docs >/dev/null 2>&1 || true
}
trap cleanup EXIT

cat <<EOF

  jobgate dev stack, everything on port $port:

    http://localhost:$port                   a page listing all this
    http://jobgate.localhost:$port           jobgate, multi-user mode, submitting to $scheduler
    http://jobgate.localhost:$port/api/docs  its API docs (Scalar)
    http://docs.localhost:$port              the docs, reloading on every change
    http://keycloak.localhost:$port          Keycloak, admin keycloak / secret

  Users jane (may submit) and joe (may not), password secret; caller token
  jgc_dev-freva. \`just try\` goes from a login to a finished job;
  \`just $scheduler-shell\` looks at the cluster. Ctrl-C stops jobgate and
  the docs; \`just down\` the rest.

EOF

# jobgate in the foreground; uvicorn ends cleanly on Ctrl-C.
"${dc[@]}" --profile "$scheduler" exec -u jobgate "$scheduler" just "$scheduler-serve" "$@"
