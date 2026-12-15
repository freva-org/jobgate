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
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    CliApp,
    CliSettingsSource,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

DISCOVERY_SUFFIX = "/.well-known/openid-configuration"

#: Environment variable naming the TOML file, if ``--config`` is not given.
CONFIG_ENV = "JOBGATE_CONFIG"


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

    token_max_lifetime_days: int = Field(90, ge=1)
    """Gateway tokens expire after at most this many days."""

    callers: dict[str, CallerConfig] = {}
    """Services that may call the gateway, by name."""

    providers: dict[str, ProviderConfig] = {}
    """Trusted identity providers, by name."""

    log_level: Literal["critical", "error", "warning", "info", "debug"] = "info"
    """Log level."""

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
        return self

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


def _with_toml(path: Path) -> type[Settings]:
    """Return a Settings class that also reads *path*, below the environment."""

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
            toml = TomlConfigSettingsSource(settings_cls, toml_file=path)
            return init_settings, env_settings, toml

    FileSettings.__name__ = Settings.__name__
    return FileSettings


def split_config_arg(
    argv: Sequence[str], environ: Mapping[str, str]
) -> tuple[Path | None, list[str]]:
    """Take ``--config FILE`` out of *argv*; fall back to ``JOBGATE_CONFIG``.

    Returns the file (or ``None``) and the remaining arguments.
    """
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", "-c", type=Path)
    known, rest = parser.parse_known_args(list(argv))
    path: Path | None = known.config
    if path is None and environ.get(CONFIG_ENV):
        path = Path(environ[CONFIG_ENV])
    return path, rest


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
        Only to name the TOML file (``JOBGATE_CONFIG``); the settings
        themselves are read from ``os.environ``.
    prog : str
        Program name for ``--help``.

    Returns
    -------
    Settings
        The validated settings.

    Raises
    ------
    FileNotFoundError
        If the TOML file named does not exist.

    """
    path, rest = split_config_arg(argv, os.environ if environ is None else environ)
    cls: type[Settings] = Settings
    if path is not None:
        if not path.is_file():
            raise FileNotFoundError(f"config file not found: {path}")
        cls = _with_toml(path)
    cli: CliSettingsSource[Settings] = CliSettingsSource(
        cls, cli_prog_name=f"{prog} [--config FILE]"
    )
    return CliApp.run(cls, cli_args=rest, cli_settings_source=cli)
