# systemd

Three units, in `contrib/systemd/` of the repository. Pick by mode and by
whether you have root:

| Unit | Runs as | Mode | Needs root to install |
|---|---|---|---|
| `jobgate-user.service` | your account, as a user service | single-user | no (lingering: once) |
| `jobgate.service` | system service, account `jobgate`, fully hardened | single-user | yes |
| `jobgate-multi-user.service` | system service, account `jobgate`, hardened as far as sudo allows | multi-user | yes |

=== "User service"

    For a service account that submits every job as itself, without root:
    `systemctl --user`. `%h` is the home directory, `%E` is
    `~/.config`, `%S` is `~/.local/state`.

    ```ini
    --8<-- "contrib/systemd/jobgate-user.service"
    ```

    ```console
    install -D -m 0644 jobgate-user.service ~/.config/systemd/user/jobgate.service
    jobgate init -o ~/.config/jobgate/jobgate.toml --provider dkrz ...
    install -D -m 0600 /dev/stdin ~/.config/jobgate/credentials/dkrz-client-secret <<< "$SECRET"
    sudo loginctl enable-linger "$USER"     # keep running after logout
    systemctl --user daemon-reload
    systemctl --user enable --now jobgate
    journalctl --user -u jobgate -f
    ```

    A user service can't drop privileges it doesn't have, so it's
    sandboxed lightly (`NoNewPrivileges`, a private umask). For more, run
    it as a system service.

=== "System service, single-user"

    The account `jobgate` submits every job as itself. Nothing in jobgate
    needs privileges, so the unit takes them all away: no capabilities, no
    setuid, a read-only system, no home directories, private `/tmp` and
    devices, a syscall filter, and only IP and Unix sockets.
    `systemd-analyze security` rates it **1.3** (0 is locked down, 10
    unprotected).

    ```ini
    --8<-- "contrib/systemd/jobgate.service"
    ```

    ```console
    useradd --system --home-dir /var/lib/jobgate --shell /usr/sbin/nologin jobgate
    python3 -m venv /opt/jobgate && /opt/jobgate/bin/pip install jobgate
    /opt/jobgate/bin/jobgate init -o /etc/jobgate/jobgate.toml ...
    chown root:jobgate /etc/jobgate/jobgate.toml && chmod 0640 /etc/jobgate/jobgate.toml
    install -D -m 0600 /dev/stdin /etc/jobgate/credentials/dkrz-client-secret <<< "$SECRET"
    install -m 0644 jobgate.service /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now jobgate
    journalctl -u jobgate -f
    ```

    The configuration file is root's and readable by the service, which
    can't change it (`root:jobgate`, `0640`). jobgate refuses one that
    others may read: see [who may read the files](configuration.md#who-may-read-the-files).

=== "System service, multi-user"

    Jobs run as each user, through `sudo -n -u USER -- sbatch ...` (or qsub,
    bsub, ...). sudo is
    setuid root, so this unit leaves out the protections that would block
    it: `NoNewPrivileges`, `RestrictSUIDSGID`, an empty
    `CapabilityBoundingSet`, `PrivateUsers`, and syscall filters against
    `@privileged`. What jobgate may do as root is limited by the
    [sudoers rule](multi-user.md#sudo): only the scheduler commands, only
    as members of the allowed groups. Everything else is sandboxed as in
    the single-user unit; home directories are read-only rather than
    hidden, and sudo's timestamp directories writable.
    `systemd-analyze security` rates it **3.9**.

    ```ini
    --8<-- "contrib/systemd/jobgate-multi-user.service"
    ```

    ```console
    useradd --system --home-dir /var/lib/jobgate --shell /usr/sbin/nologin jobgate
    python3 -m venv /opt/jobgate && /opt/jobgate/bin/pip install jobgate
    /opt/jobgate/bin/jobgate init -o /etc/jobgate/jobgate.toml \
        --mode multi-user --allowed-group hpc ...
    chown root:jobgate /etc/jobgate/jobgate.toml && chmod 0640 /etc/jobgate/jobgate.toml
    install -m 0440 contrib/sudoers/jobgate /etc/sudoers.d/jobgate
    visudo -cf /etc/sudoers.d/jobgate
    install -D -m 0600 /dev/stdin /etc/jobgate/credentials/dkrz-client-secret <<< "$SECRET"
    install -m 0644 jobgate-multi-user.service /etc/systemd/system/jobgate.service
    systemctl daemon-reload
    systemctl enable --now jobgate
    ```

## Secrets in units

Each unit hands the provider's client secret over with `LoadCredential=`:
the file stays root's (or yours, for the user service), and the service
reads a private copy from `$CREDENTIALS_DIRECTORY`, where jobgate finds it
by its name, `JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET`. One line per secret;
rename `DKRZ` to your provider's name in upper case. See
[Secrets](configuration.md#secrets).

## Adapting the units

- **Other places:** change `ExecStart` (where jobgate is installed) and
  `--config`.
- **PostgreSQL:** set `database_url` in the configuration and remove the
  `Environment=JOBGATE_DATABASE_URL=...` line, which points at SQLite in
  the state directory.
- **Port 443 without a proxy:** in the single-user unit, set both
  `CapabilityBoundingSet=CAP_NET_BIND_SERVICE` and
  `AmbientCapabilities=CAP_NET_BIND_SERVICE` (commented in the file). The
  multi-user unit keeps capabilities for sudo; add
  `AmbientCapabilities=CAP_NET_BIND_SERVICE` there.
- **Several instances** (behind a load balancer): a PostgreSQL database,
  and `migrate_on_start = false` with `jobgate migrate` run once per
  upgrade (see [Operations](operations.md#upgrades)).

## Checking the units

`contrib/check.sh` verifies the three units (any warning fails), keeps
their `systemd-analyze security` exposure below 2.0 and 4.5, and checks the
sudoers rule; CI runs it. On the host, after a change:

```console
systemd-analyze verify /etc/systemd/system/jobgate.service
systemd-analyze security jobgate.service
```
