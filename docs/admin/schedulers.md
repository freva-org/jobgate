# Schedulers

jobgate works the same on every scheduler: a request asks for CPUs,
memory, time, a queue, an account and a directory, and jobgate turns them
into the scheduler's own submit command (through
[reflow](https://reflow-hpc.org)). This page has what differs: the
settings, the commands and their sudo rule, how a request is written for
each scheduler, and how jobgate learns how a job ended.

| `scheduler.type` | Scheduler | Tested against |
|---|---|---|
| `slurm` | Slurm | a real one, in the dev containers and CI |
| `pbs` | PBS Pro, OpenPBS | a real OpenPBS 23.06, in the dev containers |
| `lsf` | IBM Spectrum LSF | recorded command output only |
| `sge` | Grid Engine (Son of, Univa, Altair) | recorded command output only |
| `flux` | Flux | recorded command output only |

LSF, Grid Engine and Flux follow their documentation; try a few jobs
before you rely on them, and tell us what you find.

## Settings

=== "Slurm"

    ```toml
    [scheduler]
    type = "slurm"
    queue = "compute"                      # a partition
    queues = ["shared"]
    allowed_submit_options = ["qos", "constraint"]
    # commands = {sbatch = "/opt/slurm/bin/sbatch"}   # if not in /usr/bin
    ```

=== "PBS"

    ```toml
    [scheduler]
    type = "pbs"
    queue = "workq"
    queues = ["express"]
    allowed_submit_options = ["P", "place"]   # -P project, -l place=...
    # commands = {qsub = "/usr/local/pbs/bin/qsub"}   # if not in /opt/pbs/bin
    ```

=== "LSF"

    ```toml
    [scheduler]
    type = "lsf"
    queue = "normal"
    allowed_submit_options = ["R", "app"]     # -R "...", -app ...
    commands = {bsub = "/opt/lsf/10.1/linux3.10-glibc2.17-x86_64/bin/bsub", bkill = "...", bjobs = "..."}
    ```

=== "Grid Engine"

    ```toml
    [scheduler]
    type = "sge"
    queue = "all.q"
    allowed_submit_options = ["P", "l"]       # -P project, -l resource=value
    ```

=== "Flux"

    ```toml
    [scheduler]
    type = "flux"
    queue = "batch"
    allowed_submit_options = ["urgency"]
    ```

`allowed_submit_options` takes names as the scheduler spells them, without
dashes and case kept: on PBS, `p` (priority) and `P` (project) are
different options. Options jobgate sets itself, and those that would run
the job as someone else, run something else or send its output elsewhere,
are refused when the settings are read, with their name.

## Commands and the sudo rule

jobgate runs these commands by absolute path; `scheduler.commands` moves
any of them. In [multi-user mode](multi-user.md) it runs them as the user,
`sudo -n -u jane -- COMMAND ...`, and the sudo rule must name the same
paths.

=== "Slurm"

    `sbatch`, `scancel`, `sacct`, `squeue`, in `/usr/bin`.

    ```text
    --8<-- "contrib/sudoers/jobgate"
    ```

=== "PBS"

    `qsub`, `qdel`, `qstat`, in `/opt/pbs/bin`.

    ```text
    --8<-- "contrib/sudoers/jobgate-pbs"
    ```

=== "LSF"

    `bsub`, `bkill`, `bjobs`. LSF has no usual place; set all three.

    ```text
    --8<-- "contrib/sudoers/jobgate-lsf"
    ```

=== "Grid Engine"

    `qsub`, `qdel`, `qstat`, `qacct`, in `/usr/bin`.

    ```text
    --8<-- "contrib/sudoers/jobgate-sge"
    ```

=== "Flux"

    `flux`, in `/usr/bin`. sudo resets the environment, so jobgate reaches
    the system instance (`flux` without `FLUX_URI`).

    ```text
    --8<-- "contrib/sudoers/jobgate-flux"
    ```

## How a request is written

The same request, `{"cpus": 4, "mem": "8G", "time": "1-00:00:00",
"queue": "compute", "workdir": "/work/ab1234/run", "output": "logs/%j.out"}`:

| | Memory | Time | Directory | Queue | Output |
|---|---|---|---|---|---|
| Slurm | `--mem 8G` | `--time 1-00:00:00` | `--chdir` | `--partition` | `logs/%j.out` |
| PBS | `-l mem=8gb` | `-l walltime=24:00:00` | the job runs `cd` first | `-q` | refused: no `%j` |
| LSF | `-M 8GB` | `-W 24:00` | `-cwd` | `-q` | `/work/ab1234/run/logs/%J.out` |
| Grid Engine | `-l h_vmem=2G` per slot | `-l h_rt=24:00:00` | `-wd` | `-q` | `/work/ab1234/run/logs/$JOB_ID.out` |
| Flux | not set | `-t 86400s` | `--cwd` | `--queue` | `logs/{{id}}.out` |

- `%j` in `output` or `error` is the job's id. PBS can't put it into a
  file name, so jobgate refuses it there (400); name files some other way.
- Relative paths are taken from `workdir` everywhere, as Slurm does.
- Grid Engine asks for the parallel environment `smp` for more than one
  CPU; the cluster must have one by that name.
- PBS's qsub copies the output files when the job ends; on a shared file
  system, its MoMs should copy with `cp` (`$usecp` in `mom_priv/config`).

## How jobgate learns how a job ended

A job's `reason` is the scheduler's word; its `outcome` is the same on
every scheduler: `completed`, `failed`, `cancelled`, `timeout` or
`out_of_memory` (see [Submitting jobs](../http-api.md#3-follow-the-job)).

| | Asks | Needs |
|---|---|---|
| Slurm | `sacct`, then `squeue --states=all` | accounting (`slurmdbd`) for jobs that ended long ago |
| PBS | `qstat -f -x` | job history on the server: `qmgr -c "set server job_history_enable = True"` |
| LSF | `bjobs -a` | finished jobs are kept for LSF's `CLEAN_PERIOD` |
| Grid Engine | `qstat -j`, then `qacct -j` | the accounting file |
| Flux | `flux jobs -a` | – |

Without the history or accounting, jobgate still sees that a job ended,
but not how: `reason` stays empty and `outcome` null.

## When it fails

jobgate answers 502 with the scheduler's or sudo's message. Common ones:

=== "Any"

    | Message | Cause |
    |---|---|
    | `sudo: a password is required` | the sudo rule doesn't match: group, path, or `NOPASSWD` |
    | `The scheduler command failed to start` | the path in `scheduler.commands` is wrong |

=== "Slurm"

    | Message | Cause |
    |---|---|
    | `Invalid account or account/partition combination` | the account isn't the user's, or not allowed on the partition |
    | `Unable to contact slurm controller` | network, `slurm.conf`, or `munged` |
    | `Invalid user id` / munge errors | `munged` not running, or another key than the cluster's |

=== "PBS"

    | Message | Cause |
    |---|---|
    | `Unauthorized Request` | the user may not do this, e.g. delete someone else's job |
    | `cannot connect to server` | `PBS_SERVER` in `/etc/pbs.conf`, or the network |
    | `Unknown queue` | `scheduler.queue` or the request's `queue` doesn't exist |
    | `Job exceeds queue resource limits` | the request asks for more than the queue allows |
