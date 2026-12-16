#!/usr/bin/env bash
# Build-time setup of the PBS dev image (run once, as root): the users of
# the Slurm image, and the sudo rule for PBS's commands.
#
#   jobgate  the service user jobgate runs as; never root
#   jane     a user jobgate submits for (Keycloak user jane)
#   joe      another user, to show that users can't touch each other's jobs
set -euo pipefail

groupadd --gid 2000 hpc
useradd --uid 990 --gid hpc --system --create-home --home-dir /var/lib/jobgate \
    --shell /bin/bash jobgate
useradd --uid 1001 --gid hpc --create-home --shell /bin/bash jane
useradd --uid 1002 --gid hpc --create-home --shell /bin/bash joe

# jobgate may run PBS's commands, without a password, as any member of hpc:
# not as root, not anything else.
cat >/etc/sudoers.d/jobgate <<'RULE'
Defaults:jobgate !requiretty, !lecture
Cmnd_Alias JOBGATE_SCHEDULER = /opt/pbs/bin/qsub, /opt/pbs/bin/qdel, /opt/pbs/bin/qstat
jobgate ALL=(%hpc) NOPASSWD: JOBGATE_SCHEDULER
RULE
chmod 0440 /etc/sudoers.d/jobgate
visudo -cf /etc/sudoers.d/jobgate

# Server, scheduler, communication daemon and MoM all on this one host.
sed -i -e 's/^PBS_START_MOM=.*/PBS_START_MOM=1/' /etc/pbs.conf
