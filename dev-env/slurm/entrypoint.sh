#!/usr/bin/env bash
# Start munge, slurmctld and slurmd, wait until the node takes jobs, then run
# the command (by default: sleep). Runs as root inside the container; jobgate
# itself runs as the user "jobgate" (`just slurm-shell`, `just slurm-serve`).
set -euo pipefail

host=$(uname -n)
host=${host%%.*}
cpus=$(nproc)
sed -e "s/@HOST@/$host/g" -e "s/@CPUS@/$cpus/g" \
    /etc/slurm/slurm.conf.in >/etc/slurm/slurm.conf

install -d -o munge -g munge -m 0755 /run/munge
install -d -o slurm -g slurm /run/slurm
rm -f /run/slurm/ready
runuser -u munge -- munged --force

# Logs go to /var/log/slurm and, for `docker logs`, to stdout.
slurmctld
slurmd
tail -n +1 -F /var/log/slurm/slurmctld.log /var/log/slurm/slurmd.log &

for _ in $(seq 60); do
    if sinfo --noheader --nodes="$host" --format=%t 2>/dev/null | grep -q idle; then
        echo "slurm: node $host is idle, ready for jobs"
        touch /run/slurm/ready
        exec "$@"
    fi
    sleep 1
done
echo "slurm: node $host did not come up, see the logs above" >&2
exit 1
