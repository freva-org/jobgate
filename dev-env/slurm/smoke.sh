#!/usr/bin/env bash
# Smoke test of the Slurm dev container, as jobgate's multi-user mode will use
# it. Run as the user "jobgate" inside the container: `just test-slurm`.
#
#   1. jobgate submits for jane through sudo; the job runs as jane and ends
#      COMPLETED.
#   2. joe can't cancel jane's job; jane can.
#   3. jobgate can't become root, or a user outside hpc.
set -euo pipefail

as() { local user=$1; shift; sudo -n -u "$user" -- "$@"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
state() { squeue --noheader --states=all --jobs="$1" --format=%T; }
owner() { squeue --noheader --states=all --jobs="$1" --format=%u; }

wait_for() {  # job id, wanted state
    local s=""
    for _ in $(seq 60); do
        s=$(state "$1")
        [ "$s" = "$2" ] && return 0
        case $s in COMPLETED|FAILED|CANCELLED|TIMEOUT|NODE_FAIL|OUT_OF_MEMORY)
            fail "job $1 ended $s, wanted $2";; esac
        sleep 1
    done
    fail "job $1 is $s after 60 s, wanted $2"
}

[ "$(id -un)" = jobgate ] || fail "run this as the user jobgate, not $(id -un)"

echo "1. submit for jane"
id=$(as jane sbatch --parsable --chdir=/tmp --output=/dev/null --job-name=smoke \
     --wrap='id -un')
wait_for "$id" COMPLETED
[ "$(owner "$id")" = jane ] || fail "job $id belongs to $(owner "$id"), not jane"
echo "   job $id ran as jane and COMPLETED"

echo "2. joe can't cancel jane's job, jane can"
id=$(as jane sbatch --parsable --chdir=/tmp --output=/dev/null --wrap='sleep 300')
wait_for "$id" RUNNING
if as joe scancel "$id" 2>/dev/null; then fail "scancel let joe cancel jane's job $id"; fi
sleep 1
[ "$(state "$id")" = RUNNING ] || fail "job $id is $(state "$id") after joe's scancel"
as jane scancel "$id"
wait_for "$id" CANCELLED
echo "   job $id: joe refused, jane CANCELLED it"

echo "3. no way to root or out of hpc"
if sudo -n -u root -- /usr/bin/squeue >/dev/null 2>&1; then fail "jobgate ran a command as root"; fi
if sudo -n -u slurm -- /usr/bin/squeue >/dev/null 2>&1; then fail "jobgate ran a command as slurm"; fi
if as jane /bin/sh -c true 2>/dev/null; then fail "jobgate ran a shell as jane"; fi
echo "   refused"

echo "slurm smoke test passed"
