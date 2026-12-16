"""Configuration: a TOML file, environment variables and command-line options.

Every setting can come from any of the three; the highest wins:

1. command-line options: ``jobgate serve --port 8443``;
2. environment variables, prefixed ``JOBGATE_``: ``JOBGATE_PORT=8443``;
3. the TOML file named by ``--config`` or ``JOBGATE_CONFIG``;
4. the defaults below.

Callers and identity providers are named tables, so one value of one entry
can come from the environment, typically a secret::

    # jobgate.toml
    [providers.dkrz]
    discovery_url = "https://kc.example.org/realms/dkrz/.well-known/openid-configuration"
    client_id = "jobgate"

    # environment
    JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET=...

On the command line such tables are JSON: ``--callers '{"freva": {...}}'``.

Secrets can also come from files, one per setting, named like its
environment variable (``JOBGATE_PROVIDERS__DKRZ__CLIENT_SECRET``), in the
directory ``--secrets-dir`` or ``JOBGATE_SECRETS_DIR`` names, or systemd's
``$CREDENTIALS_DIRECTORY`` (``LoadCredential=``). They rank between the
environment and the TOML file.
"""

from __future__ import annotations

import argparse
import os
import re
import stat
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    CliApp,
    CliSettingsSource,
    NestedSecretsSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from .jobstate import RefreshPolicy
from .schedulers import SCHEDULERS, Scheduler, SchedulerType

DISCOVERY_SUFFIX = "/.well-known/openid-configuration"

#: Environment variable naming the TOML file, if ``--config`` is not given.
CONFIG_ENV = "JOBGATE_CONFIG"

#: Environment variable naming the secrets directory, if ``--secrets-dir``
#: is not given; then systemd's credentials directory, if any.
SECRETS_ENV = "JOBGATE_SECRETS_DIR"
CREDENTIALS_ENV = "CREDENTIALS_DIRECTORY"

#: What an environment variable's name may look like.
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

#: Variables no request may set, whatever the configuration says: they
#: decide which programs and libraries run (or how the shell starts), or
#: they are the scheduler's own.
PROTECTED_ENV = frozenset(
    {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "IFS", "ENV", "BASH_ENV", "CDPATH"}
    | {"PERL5LIB", "PERLLIB", "PERL5OPT", "RUBYLIB", "RUBYOPT", "NODE_OPTIONS"}
    | {"TMPDIR", "GCONV_PATH", "LOCPATH", "HOSTALIASES", "MALLOC_CHECK_"}
)
PROTECTED_ENV_PREFIXES = (
    "LD_",
    "DYLD_",
    "PYTHON",
    "BASH_FUNC_",
    "SLURM_",
    "SBATCH_",
    "PBS_",
    "LSB_",
    "LSF_",
    "SGE_",
    "FLUX_",
)

#: What every job leaves out of the environment it inherits, by default:
#: what makes a program load other code than its own.
DEFAULT_UNSET_ENV = [
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "LD_AUDIT",
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "PYTHONUSERBASE",
    "PYTHONINSPECT",
    "BASH_ENV",
    "ENV",
    "PERL5LIB",
    "PERL5OPT",
]


def protected_env(name: str) -> bool:
    """Whether no request may ever set the environment variable *name*."""
    upper = name.upper()
    return upper in PROTECTED_ENV or upper.startswith(PROTECTED_ENV_PREFIXES)


def _env_names(names: list[str], what: str) -> list[str]:
    for name in names:
        if not ENV_NAME.fullmatch(name):
            raise ValueError(f"{what}: {name!r} is no environment variable name")
    return names


class ProgramConfig(BaseModel):
    """A program callers may run as jobs, under a name."""

    model_config = ConfigDict(extra="forbid", use_attribute_docstrings=True)

    path: str
    """Its absolute path, on the nodes the jobs run on. Requests name the
    program, never a path: nothing earlier in a user's ``PATH`` can stand
    in for it."""

    args_prefix: list[str] = []
    """What its arguments must start with, e.g. ``["plugin"]``: then
    ``freva-client plugin ...`` may run, ``freva-client databrowser ...``
    not."""

    @field_validator("path")
    @classmethod
    def _absolute(cls, path: str) -> str:
        if not PurePosixPath(path).is_absolute():
            raise ValueError(f"{path!r}: give an absolute path")
        return path


class CallerConfig(BaseModel):
    """A service that may call the gateway, such as freva-rest."""

    model_config = ConfigDict(extra="forbid", use_attribute_docstrings=True)

    token_sha256: list[str] = Field(min_length=1)
    """SHA-256 hex digests of the caller's server tokens.

    Several allow rotating a token without downtime. ``jobgate caller-token``
    makes a token and its digest; the token itself never goes in here.
    """

    clients: list[str] = Field(min_length=1)
    """The caller's OIDC clients: user tokens it sends must have one of these
    as ``azp``."""

    max_tokens_per_user: int = Field(20, ge=1)
    """Live gateway tokens one user may hold through this caller."""

    programs: list[str] = ["freva-client"]
    """The programs (names in ``[programs]``) this caller may run as jobs."""

    environment: list[str] = []
    """Environment variables this caller's requests may set for a job, e.g.
    ``["FREVA_RUN_TOKEN"]`` for a token the job sends its output with.
    Never one that decides what runs (``PATH``, ``LD_*``, ``PYTHON*``,
    ...), nor the scheduler's own, nor one of ``job_environment``."""

    allow_any_command: bool = False
    """Let requests run any program, by absolute path, not only
    ``programs``. Development only: ``jobgate serve`` refuses it without
    ``--dev``."""

    @field_validator("environment")
    @classmethod
    def _settable(cls, names: list[str]) -> list[str]:
        _env_names(names, "environment")
        for name in names:
            if protected_env(name):
                raise ValueError(
                    f"environment: requests may never set {name!r}: it decides "
                    "what runs, or it is the scheduler's"
                )
        return names

    @model_validator(mode="after")
    def _digests(self) -> CallerConfig:
        for digest in self.token_sha256:
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ValueError(
                    "token_sha256 holds SHA-256 hex digests (64 characters "
                    "0-9a-f), not tokens: see `jobgate caller-token`"
                )
        return self


class ProviderConfig(BaseModel):
    """An identity provider the gateway trusts."""

    model_config = ConfigDict(extra="forbid", use_attribute_docstrings=True)

    discovery_url: str = ""
    """The provider's ``.well-known/openid-configuration`` URL."""

    issuer: str | None = None
    """Expected issuer; default: the discovery URL without its suffix."""

    jwks_uri: str | None = None
    """Key set URL, instead of the discovery document's."""

    audience: str = "jobgate"
    """The audience (``aud``) tokens must have: the gateway's client."""

    client_id: str | None = None
    """The gateway's own client at this provider, to exchange tokens."""

    client_secret: SecretStr | None = None
    """Its secret; set it with JOBGATE_PROVIDERS__<NAME>__CLIENT_SECRET."""

    exchange: bool = True
    """Exchange the user tokens callers send (Keycloak); off: only validate
    them (Entra ID)."""

    user_claim: str = "preferred_username"
    """The claim that holds the system user name."""

    required_claims: dict[str, Any] = {}
    """Claims a token must have before it gets a gateway token, such as a
    role only LDAP users have: ``{"roles": ["hpc-user"]}``."""

    @model_validator(mode="after")
    def _complete(self) -> ProviderConfig:
        if not self.discovery_url and not (self.issuer and self.jwks_uri):
            raise ValueError("give discovery_url, or both issuer and jwks_uri")
        if self.exchange and not self.client_id:
            raise ValueError(
                "exchange needs client_id: the gateway's own client at the "
                "provider (or set exchange = false)"
            )
        return self

    @property
    def expected_issuer(self) -> str:
        """The ``iss`` this provider's tokens carry."""
        if self.issuer:
            return self.issuer
        return self.discovery_url.removesuffix(DISCOVERY_SUFFIX)


class MultiUserConfig(BaseModel):
    """Who the gateway may act for in multi-user mode."""

    model_config = ConfigDict(extra="forbid", use_attribute_docstrings=True)

    sudo: str = "/usr/bin/sudo"
    """The sudo binary; commands run as ``sudo -n -u <user> -- ...``."""

    allowed_groups: list[str] = []
    """Users must be in one of these groups."""

    min_uid: int = Field(1000, ge=1)
    """Users must have at least this uid, so no system account is ever used."""


class SchedulerConfig(BaseModel):
    """The workload manager jobs go to."""

    model_config = ConfigDict(extra="forbid", use_attribute_docstrings=True)

    type: SchedulerType = "slurm"
    """The scheduler: ``slurm``, ``pbs`` (PBS Pro, OpenPBS), ``lsf``,
    ``sge`` (Grid Engine) or ``flux``."""

    commands: dict[str, str] = {}
    """The scheduler's commands by absolute path, where they aren't at the
    usual place, e.g. ``{qsub = "/opt/pbs/bin/qsub"}``. In multi-user mode
    the sudo rule names the same paths. Usual places: Slurm
    ``/usr/bin/{sbatch,scancel,sacct,squeue}``; PBS
    ``/opt/pbs/bin/{qsub,qdel,qstat}``; LSF ``/usr/bin/{bsub,bkill,bjobs}``;
    Grid Engine ``/usr/bin/{qsub,qdel,qstat,qacct}``; Flux
    ``/usr/bin/flux``."""

    account: str = ""
    """The account (project) jobs are charged to unless the request names
    one; empty: the user's default account. Only in multi-user mode may a
    request name another; the scheduler checks the user may use it."""

    queue: str = ""
    """The queue (on Slurm: partition) jobs go to unless the request names
    one; empty: the scheduler's default."""

    queues: list[str] = []
    """Queues (on Slurm: partitions) a request may choose, besides the
    default one."""

    allowed_submit_options: list[str] = []
    """Scheduler-specific options requests may set, by name without
    dashes, as the scheduler spells them: e.g. ``["constraint", "qos"]``
    on Slurm, ``["P", "place"]`` on PBS (a single letter is qsub's option,
    anything else a resource, ``-l name=value``). Never those jobgate sets,
    nor those that change who the job runs as or what it runs: refused
    here with their name."""

    max_parallel_queries: int = Field(4, ge=1)
    """Scheduler commands jobgate runs at the same time, at most."""

    @field_validator("allowed_submit_options")
    @classmethod
    def _plain_option_names(cls, names: list[str]) -> list[str]:
        for name in names:
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
                raise ValueError(f"{name!r}: give an option's name, e.g. qos")
        return names

    @model_validator(mode="after")
    def _known_commands_and_options(self) -> SchedulerConfig:
        kind = SCHEDULERS[self.type]
        unknown = sorted(set(self.commands) - set(kind.commands))
        if unknown:
            raise ValueError(
                f"commands: {', '.join(unknown)}: not {kind.title}'s; it runs "
                + ", ".join(kind.commands)
            )
        for name, path in self.commands.items():
            if not PurePosixPath(path).is_absolute():
                raise ValueError(f"commands.{name}: give an absolute path")
        for name in self.allowed_submit_options:
            if {name, name.replace("_", "-")} & kind.forbidden:
                raise ValueError(
                    f"allowed_submit_options: callers may never set {name!r} on "
                    f"{kind.title}"
                )
        return self

    @property
    def kind(self) -> Scheduler:
        """What jobgate knows about this scheduler."""
        return SCHEDULERS[self.type]

    def command_paths(self) -> dict[str, str]:
        """Every command the scheduler runs, by absolute path."""
        return {**self.kind.commands, **self.commands}


class Settings(BaseSettings):
    """All jobgate settings."""

    model_config = SettingsConfigDict(
        env_prefix="JOBGATE_",
        env_nested_delimiter="__",
        nested_model_default_partial_update=True,
        extra="forbid",
        use_attribute_docstrings=True,
        cli_kebab_case=True,
        cli_implicit_flags=True,
    )

    host: str = "127.0.0.1"
    """Address to listen on."""

    port: int = Field(7777, ge=1, le=65535)
    """Port to listen on."""

    tls_cert: Path | None = None
    """TLS certificate (PEM, with the chain); with tls_key: serve HTTPS."""

    tls_key: Path | None = None
    """TLS private key (PEM)."""

    allow_plain_http: bool = False
    """Serve plain HTTP on a non-loopback address (behind a TLS proxy only)."""

    public_url: str | None = None
    """The URL users reach the gateway at, e.g.
    ``https://jobgate.example.org`` or, behind a proxy that strips a path
    prefix, ``https://services.example.org/jobgate``. The API docs show it
    and send their test requests there. Unset: the docs use the address
    each request came to (host and scheme from a trusted proxy's
    ``X-Forwarded-*`` headers), without a path prefix."""

    forwarded_allow_ips: list[str] = ["127.0.0.1", "::1"]
    """Proxies whose ``X-Forwarded-For`` and ``X-Forwarded-Proto`` headers
    are believed (addresses or networks, or ``*`` for any). Only the reverse
    proxy in front of the gateway belongs here."""

    allow_root: bool = False
    """Start as uid 0. Only for containers whose root is not the host's
    root, such as rootless podman; never on a real host."""

    database_url: str = "sqlite+aiosqlite:///jobgate.db"
    """SQLAlchemy async URL; Postgres: postgresql+asyncpg://..."""

    migrate_on_start: bool = True
    """Bring the database schema up to date when the server starts."""

    mode: Literal["single-user", "multi-user"] = "single-user"
    """single-user: jobs run as the gateway's own account; multi-user: as the
    user, through sudo."""

    multi_user: MultiUserConfig = MultiUserConfig()
    """Multi-user mode: sudo and who the gateway may act for."""

    scheduler: SchedulerConfig = SchedulerConfig()
    """The workload manager jobs go to."""

    openapi: bool = True
    """Serve the API docs at ``/api/docs`` and the OpenAPI schema at
    ``/api/docs/openapi.json``."""

    token_max_lifetime_days: int = Field(90, ge=1)
    """Gateway tokens expire after at most this many days."""

    job_refresh_seconds: float = Field(10.0, gt=0)
    """Ask the scheduler about an unfinished job at most this often; reads in
    between answer from the database."""

    job_reason_wait_seconds: float = Field(600.0, ge=0)
    """How long to keep asking about a job that ended before the scheduler's
    accounting said why."""

    programs: dict[str, ProgramConfig] = {}
    """Programs jobs may run, by the name requests use: e.g.
    ``[programs.freva-client]`` with ``path`` and ``args_prefix``. Each
    caller lists the ones it may run (default: ``freva-client``)."""

    job_environment: dict[str, str] = {"PATH": "/usr/local/bin:/usr/bin:/bin"}
    """Variables every job gets, whatever it inherits from the submitting
    process or the user's shell, and that no request can change."""

    job_unset_environment: list[str] = DEFAULT_UNSET_ENV
    """Variables every job leaves out of what it inherits: by default those
    that make a program load other code than its own (``LD_PRELOAD``,
    ``PYTHONPATH``, ...). The scheduler's own (``SLURM_*``, ...) stay."""

    audit_retention_days: int | None = Field(None, ge=1)
    """Delete audit entries older than this many days; unset: keep them."""

    callers: dict[str, CallerConfig] = {}
    """Services that may call the gateway, by name."""

    providers: dict[str, ProviderConfig] = {}
    """Trusted identity providers, by name."""

    log_level: Literal["critical", "error", "warning", "info", "debug"] = "info"
    """Log level."""

    @field_validator("public_url")
    @classmethod
    def _http_url(cls, url: str | None) -> str | None:
        if url is None or not url.strip():
            return None
        parts = urlsplit(url.strip())
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("give an http(s) URL, e.g. https://jobgate.example.org")
        if parts.query or parts.fragment:
            raise ValueError("no query or fragment in public_url")
        return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))

    @model_validator(mode="after")
    def _consistent(self) -> Settings:
        if (self.tls_cert is None) != (self.tls_key is None):
            raise ValueError("give both tls_cert and tls_key, or neither")
        owners: dict[str, str] = {}
        for name, caller in self.callers.items():
            for client in caller.clients:
                if client in owners:
                    raise ValueError(
                        f"client {client!r} belongs to callers {owners[client]!r} "
                        f"and {name!r}: a client identifies one caller"
                    )
                owners[client] = name
        if self.mode == "multi-user" and not self.multi_user.allowed_groups:
            raise ValueError("multi-user mode needs multi_user.allowed_groups")
        _env_names(list(self.job_environment), "job_environment")
        _env_names(self.job_unset_environment, "job_unset_environment")
        if "PATH" not in self.job_environment:
            raise ValueError(
                "job_environment needs PATH: what jobs find their programs by"
            )
        for name, caller in self.callers.items():
            unknown = [p for p in caller.programs if p not in self.programs]
            if unknown:
                raise ValueError(
                    f"callers.{name}.programs: {', '.join(unknown)} not in "
                    f"[programs]; define it, e.g. [programs.{unknown[0]}] with "
                    "its path"
                )
            fixed = sorted(set(caller.environment) & set(self.job_environment))
            if fixed:
                raise ValueError(
                    f"callers.{name}.environment: {', '.join(fixed)} is set by "
                    "job_environment; requests can't change it"
                )
        return self

    def dev_only(self) -> list[str]:
        """Return the settings only ``--dev`` allows, as messages."""
        return [
            f"callers.{name}.allow_any_command lets requests run any program"
            for name, caller in self.callers.items()
            if caller.allow_any_command
        ]

    @property
    def refresh_policy(self) -> RefreshPolicy:
        """When cached job states are asked about again."""
        return RefreshPolicy(
            interval=timedelta(seconds=self.job_refresh_seconds),
            reason_wait=timedelta(seconds=self.job_reason_wait_seconds),
        )

    @property
    def tls(self) -> bool:
        """Whether the server speaks HTTPS itself."""
        return self.tls_cert is not None

    def caller_of_client(self, client: str) -> str | None:
        """Return the name of the caller *client* belongs to."""
        for name, caller in self.callers.items():
            if client in caller.clients:
                return name
        return None

    def provider_for_issuer(self, issuer: str) -> tuple[str, ProviderConfig] | None:
        """Return the provider whose tokens carry *issuer*, with its name."""
        for name, provider in self.providers.items():
            if provider.expected_issuer == issuer:
                return name, provider
        return None


class _ValuesOnly(Settings):
    """Settings from the values given, nothing else: no environment, no files."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def settings_of(**values: Any) -> Settings:
    """Return settings with *values* and defaults only.

    Unlike ``Settings(**values)``, the environment, secret files and the TOML
    file play no part: for when the settings must not depend on where the
    code runs, e.g. to check a file `jobgate init` wrote, or to build the
    OpenAPI schema.
    """
    return _ValuesOnly(**values)


def _with_sources(toml: Path | None, secrets: Path | None) -> type[Settings]:
    """Return a Settings class that also reads *toml* and *secrets*.

    Highest first: arguments, environment, secret files, TOML file.
    """

    class FileSettings(Settings):
        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
            if secrets is not None:
                sources.append(
                    NestedSecretsSettingsSource(
                        file_secret_settings,
                        secrets_dir=secrets,
                        secrets_dir_missing="error",
                        secrets_nested_delimiter="__",
                        secrets_prefix="JOBGATE_",
                    )
                )
            if toml is not None:
                sources.append(TomlConfigSettingsSource(settings_cls, toml_file=toml))
            return tuple(sources)

    FileSettings.__name__ = Settings.__name__
    return FileSettings


class UnsafeFileError(Exception):
    """A config or secrets file that others may read, refused outside dev mode."""


class DevOnlyError(Exception):
    """A setting for development only, refused without ``--dev``."""


#: The flag that lets a config or secrets file others may read through.
DEV_FLAG = "--dev"


def permission_problem(mode: int, owner: int) -> str | None:
    """Say what is wrong with a secret file's *mode*, or ``None``.

    Such a file may be read and written by its owner alone (``0600`` or
    stricter), or also read by its group when root owns it (``0640``, e.g.
    ``root:jobgate``, so the service can read but not change it). Nobody
    else may read it, and no group may write it.

    Parameters
    ----------
    mode : int
        The permission bits (``stat.S_IMODE``).
    owner : int
        The owner's uid.
    """
    if mode & 0o002:
        return "others may write it"
    if mode & 0o004:
        return "others may read it"
    if mode & 0o001:
        return "others may execute it"
    if mode & 0o020:
        return "its group may write it"
    if mode & 0o040 and owner != 0:
        return "its group may read it, and its owner isn't root"
    return None


def check_private(path: Path) -> None:
    """Refuse *path* if anyone but its owner (and root's group) may read it.

    Raises
    ------
    UnsafeFileError
        If `permission_problem` finds one.
    """
    info = path.stat()
    mode = stat.S_IMODE(info.st_mode)
    problem = permission_problem(mode, info.st_uid)
    if problem is not None:
        raise UnsafeFileError(
            f"{path}: {problem} (mode {mode:04o}). It may hold secrets: "
            f"chmod 600 it, or 640 with root as its owner ({DEV_FLAG} skips "
            "this check, for development only)."
        )


def check_secret_files(config: Path | None, secrets: Path | None) -> None:
    """Refuse the config file, or any file in the secrets directory, others may read.

    Raises
    ------
    UnsafeFileError
        For the first file that `check_private` refuses.
    """
    if config is not None:
        check_private(config)
    if secrets is not None:
        for path in sorted(secrets.rglob("*")):
            if path.is_file():
                check_private(path)


def split_dev_flag(argv: Sequence[str]) -> tuple[bool, list[str]]:
    """Take ``--dev`` out of *argv*: whether it was there, and the rest."""
    rest = [arg for arg in argv if arg != DEV_FLAG]
    return len(rest) != len(argv), rest


def split_config_arg(
    argv: Sequence[str], environ: Mapping[str, str]
) -> tuple[Path | None, list[str]]:
    """Take ``--config FILE`` out of *argv*; fall back to ``JOBGATE_CONFIG``.

    Returns the file (or ``None``) and the remaining arguments.
    """
    path, _, rest = split_file_args(argv, environ)
    return path, rest


def split_file_args(
    argv: Sequence[str], environ: Mapping[str, str]
) -> tuple[Path | None, Path | None, list[str]]:
    """Take ``--config FILE`` and ``--secrets-dir DIR`` out of *argv*.

    Falls back to ``JOBGATE_CONFIG``, and to ``JOBGATE_SECRETS_DIR`` then
    ``CREDENTIALS_DIRECTORY``. Returns the file, the directory (either may
    be ``None``) and the remaining arguments.
    """
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", "-c", type=Path)
    parser.add_argument("--secrets-dir", type=Path)
    known, rest = parser.parse_known_args(list(argv))
    path: Path | None = known.config
    if path is None and environ.get(CONFIG_ENV):
        path = Path(environ[CONFIG_ENV])
    secrets: Path | None = known.secrets_dir
    for name in (SECRETS_ENV, CREDENTIALS_ENV):
        if secrets is None and environ.get(name):
            secrets = Path(environ[name])
    return path, secrets, rest


def load_settings(
    argv: Sequence[str] = (),
    *,
    environ: Mapping[str, str] | None = None,
    prog: str = "jobgate",
) -> Settings:
    """Read the settings from *argv*, the environment and the TOML file.

    Parameters
    ----------
    argv : Sequence[str]
        Command-line options, ``--config FILE`` among them.
    environ : Mapping[str, str] | None
        Only to name the TOML file (``JOBGATE_CONFIG``) and the secrets
        directory; the settings themselves are read from ``os.environ``.
    prog : str
        Program name for ``--help``.

    Returns
    -------
    Settings
        The validated settings.

    Raises
    ------
    FileNotFoundError
        If the TOML file or the secrets directory named does not exist.
    UnsafeFileError
        If others may read the TOML file or a file in the secrets
        directory, and *argv* has no ``--dev``.
    DevOnlyError
        If a setting is for development only (`Settings.dev_only`), and
        *argv* has no ``--dev``.

    """
    dev, argv = split_dev_flag(argv)
    path, secrets, rest = split_file_args(
        argv, os.environ if environ is None else environ
    )
    if path is not None and not path.is_file():
        raise FileNotFoundError(f"config file not found: {path}")
    if secrets is not None and not secrets.is_dir():
        raise FileNotFoundError(f"secrets directory not found: {secrets}")
    if not dev:
        check_secret_files(path, secrets)
    cls: type[Settings] = Settings
    if path is not None or secrets is not None:
        cls = _with_sources(path, secrets)
    cli: CliSettingsSource[Settings] = CliSettingsSource(
        cls, cli_prog_name=f"{prog} [--config FILE] [--secrets-dir DIR] [--dev]"
    )
    settings = CliApp.run(cls, cli_args=rest, cli_settings_source=cli)
    problems = [] if dev else settings.dev_only()
    if problems:
        raise DevOnlyError(
            "; ".join(problems) + f": for development only ({DEV_FLAG} allows it)"
        )
    return settings
