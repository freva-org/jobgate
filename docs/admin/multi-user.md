# Multi-user mode

In multi-user mode every job runs as the user it's for: jobgate runs
`sudo -n -u jane -- /usr/bin/sbatch ...`, and Slurm sees jane submit,
charges jane's account and enforces jane's limits. jobgate itself stays an
unprivileged account; the sudoers rule decides what it may do.

## What the host needs

- **The cluster's users and groups**, as on the login nodes (LDAP, SSSD):
  `id jane` must work on the gateway host.
- **The Slurm client**, set up for the cluster: the same `slurm.conf`, and
  `munged` running with the cluster's key. As a user, `sbatch --wrap
  hostname` must work.
- **sudo**, with the rule below.
- **A service account**, e.g. `jobgate`, not in any of the allowed groups.

## sudo

`contrib/sudoers/jobgate` lets jobgate run the four scheduler commands, by
absolute path, as members of the group `hpc`, without a password; nothing
else, and never as root:

```text
--8<-- "contrib/sudoers/jobgate"
```

```console
install -m 0440 contrib/sudoers/jobgate /etc/sudoers.d/jobgate
visudo -cf /etc/sudoers.d/jobgate
```

Adjust the group to jobgate's `multi_user.allowed_groups`, and the paths to
`scheduler.sbatch`, `scheduler.squeue`, `scheduler.scancel` and
`scheduler.sacct` if the scheduler lives elsewhere.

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
charge; Slurm refuses an account the user doesn't belong to. In
single-user mode the account is always `scheduler.account`.

## Trying it by hand

As root, check that the service account can do what jobgate will, and
nothing more:

```console
sudo -u jobgate sudo -n -u jane -- /usr/bin/squeue --me        # works
sudo -u jobgate sudo -n -u jane -- /usr/bin/sbatch --wrap hostname --chdir /tmp
sudo -u jobgate sudo -n -u root -- /usr/bin/squeue             # refused
sudo -u jobgate sudo -n -u jane -- /bin/sh                     # refused
```

## When it fails

jobgate answers 502 with the scheduler's or sudo's message:

| Message | Cause |
|---|---|
| `sudo: a password is required` | the sudoers rule doesn't match: group, path, or `NOPASSWD` |
| `Invalid account or account/partition combination` | the account isn't the user's, or not allowed on the partition |
| `Unable to contact slurm controller` | network, `slurm.conf`, or `munged` |
| `Invalid user id` / munge errors | `munged` not running, or another key than the cluster's |

The gateway's [development setup](https://github.com/freva-org/jobgate/tree/main/dev-env/slurm)
runs all of this in one container: Slurm with accounting, users jane and
joe, and this sudo rule.
