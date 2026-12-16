#!/usr/bin/env bash
# Build-time setup of jobgate on freva-service-config's one-node clusters
# (freva-dev-slurm, freva-dev-pbs), run once, as root:
#
#   setup.sh COMMAND...   the scheduler commands jobgate may run as users
#
# The base images have jane (1001) and joe (1002) in the group hpc. This
# adds the user jobgate runs as, also in hpc (the Slurm image gives every
# member an association at start), and the sudo rule of multi-user mode:
# jobgate may run COMMAND, without a password, as any member of hpc; not as
# root, nothing else.
set -euo pipefail
[ $# -gt 0 ] || { echo "usage: setup.sh COMMAND..." >&2; exit 2; }

# Outside the range of system users, which the base image's packages take.
useradd --uid 1990 --gid hpc --create-home --home-dir /var/lib/jobgate \
    --shell /bin/bash jobgate

commands=$(printf '%s, ' "$@")
cat >/etc/sudoers.d/jobgate <<RULE
Cmnd_Alias JOBGATE_SCHEDULER = ${commands%, }
jobgate ALL=(%hpc) NOPASSWD: JOBGATE_SCHEDULER
RULE
chmod 0440 /etc/sudoers.d/jobgate
visudo -cf /etc/sudoers.d/jobgate

# The jobs' folder, mounted from the host (JOBGATE_DEV_OUTPUT): everyone may
# write in it, nobody may touch another's files, as in /tmp. Runs at every
# start, before the cluster reports ready.
cat >/etc/dev-cluster/init.d/50-jobgate-output.sh <<'HOOK'
mkdir -p /tmp/jobgate
chmod 1777 /tmp/jobgate
HOOK
