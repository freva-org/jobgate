# Installation

jobgate runs on a host that can submit to the cluster: a login node, a
dedicated submit VM, or a container with the scheduler's client tools.

## What the host needs

- **Python 3.11 or newer.**
- **The scheduler's client tools**, set up for the cluster: Slurm, PBS,
  LSF, Grid Engine or Flux, configured as on a login node (Slurm: the
  cluster's `slurm.conf` and `munged` with its key; PBS: `PBS_SERVER` in
  `/etc/pbs.conf`). If submitting a job by hand works on the host,
  jobgate's commands will too. [Schedulers](schedulers.md) lists the
  commands jobgate runs.
- **A service account** to run as, e.g. `jobgate`; never root.
- **Multi-user mode only:** `sudo`, and the users and groups of the cluster
  (LDAP or SSSD), so `sudo -u jane` works. See
  [Multi-user mode](multi-user.md).
- **A database:** SQLite (the default, a file) for one instance;
  PostgreSQL to run several.

## Install

jobgate is on PyPI. Install it into its own environment, not the system's
Python.

=== "pip"

    ```console
    python3 -m venv /opt/jobgate
    /opt/jobgate/bin/pip install jobgate            # with PostgreSQL: "jobgate[postgres]"
    /opt/jobgate/bin/jobgate --version
    ```

=== "uv"

    ```console
    uv venv /opt/jobgate
    uv pip install --python /opt/jobgate jobgate    # with PostgreSQL: "jobgate[postgres]"
    /opt/jobgate/bin/jobgate --version
    ```

    For a [user service](systemd.md), `uv tool install jobgate` puts
    `jobgate` into `~/.local/bin`.

=== "pipx"

    ```console
    pipx install jobgate                             # with PostgreSQL: "jobgate[postgres]"
    ~/.local/bin/jobgate --version
    ```

    pipx installs for the current user, into `~/.local/bin`: a fit for a
    [user service](systemd.md).

=== "conda / mamba / micromamba"

    jobgate isn't on conda-forge; make an environment with Python, then
    install jobgate into it with pip:

    ```console
    micromamba create -p /opt/jobgate -c conda-forge "python>=3.11" pip
    /opt/jobgate/bin/pip install jobgate             # with PostgreSQL: "jobgate[postgres]"
    /opt/jobgate/bin/jobgate --version
    ```

    `conda` and `mamba` take the same arguments.

The [systemd units](systemd.md) expect `/opt/jobgate/bin/jobgate` (system
services) or `~/.local/bin/jobgate` (user service); adjust `ExecStart` for
other places.

## Next

1. Write a configuration with [`jobgate init`](configuration.md#start-with-jobgate-init).
2. Choose how users reach the gateway: [directly with TLS, or behind a
   reverse proxy](webserver.md).
3. Run it as a [systemd service](systemd.md).
4. For multi-user mode, set up [sudo and the scheduler](multi-user.md).
