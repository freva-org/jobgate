"""``jobgate init``: a commented configuration file to start from.

`render_config` writes every setting into the file, with its description:
the ones chosen as values, the rest commented out with their defaults. It
is pure; the command (`jobgate.cli`) makes the caller token and writes the
file. The result is checked with `check_config` before it is written.
"""

from __future__ import annotations

import dataclasses
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from . import __version__
from .config import Settings, settings_of
from .settingsdoc import Option, comment, options, toml_value

DOCS = "https://freva-org.github.io/jobgate/"

PROVIDER_EXAMPLE: dict[str, Any] = {
    "discovery_url": "https://kc.example.org/realms/dkrz/.well-known/openid-configuration",
    "client_id": "jobgate",
    "required_claims": {"realm_access.roles": ["hpc-user"]},
}
CALLER_EXAMPLE: dict[str, Any] = {
    "token_sha256": ["<from: jobgate caller-token --name freva>"],
    "clients": ["freva"],
}
PROGRAM_EXAMPLE: dict[str, Any] = {
    "path": "/opt/freva/bin/freva-client",
    "args_prefix": ["plugin"],
}


@dataclass
class Choices:
    """What ``jobgate init`` was told."""

    values: dict[str, Any] = field(default_factory=dict)
    """Settings by dotted key, e.g. ``{"port": 8443, "scheduler.account":
    "ab1234"}``."""
    provider: str | None = None
    """The identity provider's name, if one was given."""
    provider_values: dict[str, Any] = field(default_factory=dict)
    caller: str | None = None
    """The first caller's name, if one was given."""
    caller_values: dict[str, Any] = field(default_factory=dict)
    programs: dict[str, dict[str, Any]] = field(default_factory=dict)
    """Programs jobs may run, by name: their ``path`` and ``args_prefix``."""


def _entry(option: Option, value: Any, *, chosen: bool, indent: str = "") -> list[str]:
    lines = comment(option.description, indent) if option.description else []
    if option.secret:
        lines += comment(
            f"Secret: not in this file. Use the environment variable {option.env}, "
            "or a file of that name in the secrets directory "
            "(systemd: LoadCredential=).",
            indent,
        )
        return [*lines, f"{indent}# {option.key.rsplit('.', 1)[-1]} = ..."]
    name = option.key.rsplit(".", 1)[-1]
    if chosen:
        return [*lines, f"{indent}{name} = {toml_value(value)}"]
    if option.required:
        return [*lines, f"{indent}# {name} = (required)"]
    if value is None:
        return [*lines, f"{indent}# {name} = (unset)"]
    return [*lines, f"{indent}# {name} = {toml_value(value)}"]


def _table(
    title: str,
    entries: Iterable[Option],
    given: dict[str, Any],
    example: dict[str, Any],
) -> list[str]:
    real = bool(given)
    lines = [f"[{title}]" if real else f"# [{title}]"]
    upper = title.rsplit(".", 1)[-1].upper()
    entries = [
        dataclasses.replace(
            option,
            env=option.env.replace("<NAME>", upper),
            description=option.description.replace("<NAME>", upper),
        )
        for option in entries
    ]
    for option in entries:
        name = option.key.rsplit(".", 1)[-1]
        if name in given:
            lines += _entry(option, given[name], chosen=True)
        elif not real and name in example:
            lines += _entry(option, example[name], chosen=False)
        else:
            lines += _entry(option, option.default, chosen=False)
        lines.append("")
    return lines


def render_config(choices: Choices) -> str:
    """Return a configuration file for *choices*, every setting described."""
    lines = [
        f"# jobgate configuration, written by `jobgate init` (jobgate {__version__}).",
        f"# Every setting is described in {DOCS}admin/settings/",
        "#",
        "# A setting can also be given as an environment variable (JOBGATE_PORT,",
        "# JOBGATE_SCHEDULER__ACCOUNT) or on the command line (--port); the",
        "# command line wins, then the environment, then secret files, then this",
        "# file. Commented-out lines show the defaults.",
        "",
    ]
    general: list[Option] = []
    sections: dict[str, list[Option]] = {}
    tables: dict[str, list[Option]] = {}
    for option in options():
        if option.table:
            tables.setdefault(option.table, []).append(option)
        elif "." in option.key:
            sections.setdefault(option.key.split(".")[0], []).append(option)
        else:
            general.append(option)
    for option in general:
        chosen = option.key in choices.values
        value = choices.values[option.key] if chosen else option.default
        lines += [*_entry(option, value, chosen=chosen), ""]
    for section, entries in sections.items():
        given = {
            key.split(".", 1)[1]: value
            for key, value in choices.values.items()
            if key.startswith(f"{section}.")
        }
        lines += _table(section, entries, given, {})
    provider = choices.provider or "dkrz"
    lines += comment(
        "Identity providers whose users the gateway serves, one table each "
        "(the name is yours)."
    )
    lines += _table(
        f"providers.{provider}",
        tables["providers"],
        choices.provider_values,
        PROVIDER_EXAMPLE,
    )
    lines += comment(
        "Programs jobs may run, one table each, by the name requests use. "
        "Callers run freva-client unless their `programs` say otherwise. "
        "Absolute paths on the nodes jobs run on."
    )
    for name, values in (choices.programs or {"freva-client": {}}).items():
        lines += _table(f"programs.{name}", tables["programs"], values, PROGRAM_EXAMPLE)
    caller = choices.caller or "freva"
    lines += comment(
        "Services that may call the gateway, one table each. `jobgate "
        "caller-token --name NAME` makes a token and its hash."
    )
    lines += _table(
        f"callers.{caller}", tables["callers"], choices.caller_values, CALLER_EXAMPLE
    )
    return "\n".join(lines).rstrip() + "\n"


def check_config(text: str) -> Settings:
    """Return the settings *text* holds, read from nowhere else.

    Raises
    ------
    pydantic.ValidationError
        What is wrong with them.

    """
    return settings_of(**tomllib.loads(text))
