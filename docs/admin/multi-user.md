# Multi-user mode

In multi-user mode every job runs as the user it's for: jobgate runs
`sudo -n -u jane -- /usr/bin/sbatch ...` (or `qsub`, `bsub`, ...), and the
scheduler sees jane submit, charges jane's account and enforces jane's
limits. jobgate itself stays an
unprivileged account; the sudoers rule decides what it may do.

## What the host needs

- **The cluster's users and groups**, as on the login nodes (LDAP, SSSD):
  `id jane` must work on the gateway host.
- **The scheduler's client**, set up for the cluster as on a login node
  (for Slurm: the same `slurm.conf`, and `munged` with the cluster's key;
  for PBS: `PBS_SERVER` in `/etc/pbs.conf`). As a user, submitting a job
  by hand must work.
- **sudo**, with the rule below.
- **A service account**, e.g. `jobgate`, not in any of the allowed groups.

## sudo

The rule lets jobgate run the scheduler's commands, by absolute path, as
members of the group `hpc`, without a password; nothing else, and never as
root. `contrib/sudoers/` has one per scheduler (all of them on
[Schedulers](schedulers.md#commands-and-the-sudo-rule)); for Slurm:

```text
--8<-- "contrib/sudoers/jobgate"
```

```console
install -m 0440 contrib/sudoers/jobgate /etc/sudoers.d/jobgate   # jobgate-pbs, ...
visudo -cf /etc/sudoers.d/jobgate
```

Adjust the group to jobgate's `multi_user.allowed_groups`, and the paths to
`scheduler.commands` if the scheduler lives elsewhere.

## jobgate's own checks

Before a user gets a gateway token, and again before each of their jobs,
jobgate checks the system user named by the identity provider's
`user_claim`:

- the user exists on the host;
- their uid is at least `multi_user.min_uid` (default 1000), so system
  accounts never qualify;
- they are in one of `multi_user.allowed_groups`.

```toml
mode = "multi-user"

[multi_user]
allowed_groups = ["hpc"]
min_uid = 1000
sudo = "/usr/bin/sudo"
```

In multi-user mode a job request may name the `account` (project) to
charge; the scheduler refuses an account the user doesn't belong to. In
single-user mode the account is always `scheduler.account`.

## Trying it by hand

As root, check that the service account can do what jobgate will, and
nothing more:

=== "Slurm"

    ```console
    sudo -u jobgate sudo -n -u jane -- /usr/bin/squeue --me        # works
    sudo -u jobgate sudo -n -u jane -- /usr/bin/sbatch --wrap hostname --chdir /tmp
    sudo -u jobgate sudo -n -u root -- /usr/bin/squeue             # refused
    sudo -u jobgate sudo -n -u jane -- /bin/sh                     # refused
    ```

=== "PBS"

    ```console
    sudo -u jobgate sudo -n -u jane -- /opt/pbs/bin/qstat          # works
    sudo -u jobgate sudo -n -u jane -- /opt/pbs/bin/qsub -- /bin/hostname
    sudo -u jobgate sudo -n -u root -- /opt/pbs/bin/qstat          # refused
    sudo -u jobgate sudo -n -u jane -- /bin/sh                     # refused
    ```

## When it fails

jobgate answers 502 with the scheduler's or sudo's message; the common ones
are on [Schedulers](schedulers.md#when-it-fails). The gateway's
[development setup](https://github.com/freva-org/jobgate/tree/main/dev-env)
runs all of this in one container, with Slurm or with OpenPBS: users jane
and joe, and the sudo rule.
