#!/usr/bin/env bash
# Build-time setup of the Slurm dev image (run once, as root).
#
# Users, all in the "hpc" group, the group jobgate's multi-user mode allows:
#
#   jobgate  the service user jobgate runs as; never root
#   jane     a user jobgate submits for (Keycloak user jane)
#   joe      another user, to show that users can't touch each other's jobs
#
# The uids are fixed so that files in the mounted checkout show the same
# owners on every machine. The entrypoint gives jane, joe and jobgate an
# association in the Slurm account "hpc"; users without one can't submit.
set -euo pipefail

groupadd --gid 2000 hpc
useradd --uid 990 --gid hpc --system --create-home --home-dir /var/lib/jobgate \
    --shell /bin/bash jobgate
useradd --uid 1001 --gid hpc --create-home --shell /bin/bash jane
useradd --uid 1002 --gid hpc --create-home --shell /bin/bash joe

# jobgate may run the scheduler commands, without a password, as any member
# of hpc: not as root, not anything else. Root is in no runas list here, so
# `sudo -u root` fails as well.
cat >/etc/sudoers.d/jobgate <<'EOF'
Defaults:jobgate !requiretty, !lecture
Cmnd_Alias JOBGATE_SCHEDULER = /usr/bin/sbatch, /usr/bin/squeue, /usr/bin/scancel, /usr/bin/sacct, /usr/bin/scontrol
jobgate ALL=(%hpc) NOPASSWD: JOBGATE_SCHEDULER
EOF
chmod 0440 /etc/sudoers.d/jobgate
visudo -cf /etc/sudoers.d/jobgate

install -d -o slurm -g slurm /var/spool/slurmctld /var/log/slurm /run/slurm
install -d /var/spool/slurmd /etc/slurm
install -d -o munge -g munge -m 0755 /run/munge
# The packages leave a key behind; make sure there is one. Every container
# of this image shares it, which is fine for a dev image and nowhere else.
[ -s /etc/munge/munge.key ] || mungekey --create --force
chown munge:munge /etc/munge/munge.key
chmod 0400 /etc/munge/munge.key

# slurmdbd refuses a config that others can read.
chown slurm:slurm /etc/slurm/slurmdbd.conf
chmod 0600 /etc/slurm/slurmdbd.conf

# MariaDB for slurmdbd: the package usually initialises it already.
install -d -o mysql -g mysql /run/mysqld
[ -d /var/lib/mysql/mysql ] || mariadb-install-db --user=mysql --skip-test-db >/dev/null
