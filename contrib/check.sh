#!/usr/bin/env bash
# Check the files in contrib/: the systemd units (verify, any warning about
# them fails; hardening scores below their limits) and the sudoers rules,
# one per scheduler.
#
# systemd-analyze verify wants the programs in ExecStart to exist: CI puts
# placeholders at /opt/jobgate/bin/jobgate and ~/.local/bin/jobgate.
set -euo pipefail
cd "$(dirname "$0")"

status=0
# Not about our files: no system bus in CI, and warnings about the host's
# own units, which verify loads too (newer systemd rejects options that
# Ubuntu's units still use, e.g. CPUAccounting=).
noise='Failed to connect to system bus|^(/usr)?/lib/systemd/|^/etc/systemd/|^/run/systemd/'
quiet() {  # what, command...: fail on a non-zero exit or any output
    local what=$1 out; shift
    if ! out=$("$@" 2>&1 | grep -Ev "$noise" || true) || [ -n "$out" ]; then
        echo "FAIL $what:"; echo "$out"; status=1
    else
        echo "ok   $what"
    fi
}

quiet "verify jobgate.service" systemd-analyze verify systemd/jobgate.service
quiet "verify jobgate-multi-user.service" \
    systemd-analyze verify systemd/jobgate-multi-user.service
quiet "verify jobgate-user.service (user)" \
    systemd-analyze --user verify systemd/jobgate-user.service

# Exposure, 0 (locked down) to 10: the single-user unit is fully sandboxed;
# the multi-user one keeps what sudo needs.
# --threshold counts tenths: 20 is an exposure of 2.0.
for unit in jobgate.service:20 jobgate-multi-user.service:45; do
    name=${unit%%:*} limit=${unit##*:}
    if systemd-analyze security --offline=true --threshold="$limit" \
        "systemd/$name" >/dev/null 2>&1; then
        echo "ok   $name exposure at most $((limit / 10)).$((limit % 10))"
    else
        echo "FAIL $name exposure:"
        systemd-analyze security --offline=true "systemd/$name" | tail -1
        status=1
    fi
done

for rule in sudoers/*; do
    if visudo -cf "$rule" >/dev/null; then
        echo "ok   $rule"
    else
        visudo -cf "$rule" || true
        status=1
    fi
done
exit $status
