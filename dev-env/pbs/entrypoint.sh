#!/usr/bin/env bash
# Start a one-node OpenPBS (server with its PostgreSQL, scheduler, comm,
# MoM), set it up on first start, wait until the node is free, then run the
# command (by default: sleep). Runs as root; jobgate runs as the user
# "jobgate" (`just pbs-shell`, `just pbs-serve`).
set -euo pipefail

host=$(uname -n)
host=${host%%.*}
# PBS refuses a hostname that resolves to a loopback address: name this
# container's own (the shared network namespace's) address. The network
# namespace's /etc/hosts is shared with the other containers; add a line.
address=$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | head -n1)
if [ -z "$address" ]; then
    echo "pbs: no non-loopback IPv4 address; PBS can't run" >&2
    exit 1
fi
if ! grep -qE "^${address}[[:space:]]+${host}\$" /etc/hosts; then
    echo "$address $host" >>/etc/hosts
fi
sed -i -e "s/^PBS_SERVER=.*/PBS_SERVER=$host/" /etc/pbs.conf

# The MoM takes orders from this server and copies output files with cp.
cat >/var/spool/pbs/mom_priv/config <<CONF
\$clienthost $host
\$usecp *:/ /
\$restrict_user_maxsysid 999
CONF

# The jobs' folder, mounted from the host (JOBGATE_DEV_OUTPUT): everyone
# may write in it, nobody may touch another's files, as in /tmp.
mkdir -p /tmp/jobgate
chmod 1777 /tmp/jobgate

rm -f /run/pbs-ready
first=false
[ -e /var/spool/pbs/datastore/PG_VERSION ] || first=true
/opt/pbs/libexec/pbs_init.d start

wait_until() {  # what, command...: up to 60 s
    local what=$1; shift
    for _ in $(seq 60); do
        "$@" >/dev/null 2>&1 && return 0
        sleep 1
    done
    echo "pbs: $what did not come up; see /var/spool/pbs/*_logs" >&2
    exit 1
}
wait_until "the server" /opt/pbs/bin/qstat -B

if $first; then
    # One node, one queue, history of finished jobs (jobgate reads how they
    # ended with qstat -x), and a scheduler pass every 5 seconds.
    qmgr() { /opt/pbs/bin/qmgr -c "$1"; }
    qmgr "create node $host" || true
    qmgr "create queue workq queue_type=execution,enabled=true,started=true" || true
    qmgr "set server default_queue = workq"
    qmgr "set server job_history_enable = True"
    qmgr "set server scheduler_iteration = 5"
fi

node_free() { /opt/pbs/bin/pbsnodes "$host" | grep -q "state = free"; }
wait_until "the node $host" node_free
echo "pbs: node $host is free, ready for jobs"
touch /run/pbs-ready

tail -n 0 -F /var/spool/pbs/server_logs/* /var/spool/pbs/mom_logs/* 2>/dev/null &
exec "$@"
