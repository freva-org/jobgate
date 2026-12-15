"""Every setting, three ways: TOML key, environment variable, command line.

`options` walks `jobgate.config.Settings`, so the settings reference in
the docs and the file ``jobgate init`` writes can't drift from the code.
Run ``python -m jobgate.settingsdoc FILE`` to write the reference page.
"""

from __future__ import annotations

import json
import re
import sys
import textwrap
import types
import typing
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Any, Literal

from pydantic import BaseModel, SecretStr
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from .config import Settings

ENV_PREFIX = "JOBGATE_"


@dataclass(frozen=True)
class Option:
    """One setting."""

    key: str
    """Its TOML key, dotted: ``port``, ``scheduler.partition``,
    ``providers.<name>.client_id``."""
    env: str
    """Its environment variable (also the name of its secret file)."""
    flag: str
    """Its command-line option."""
    type: str
    """Its type, for people."""
    default: Any
    """Its default; `PydanticUndefined` if required."""
    description: str
    """What it does, as Markdown."""
    secret: bool = False
    """Whether it holds a secret."""
    table: str = ""
    """The named table it belongs to (``callers``, ``providers``), if any."""

    @property
    def required(self) -> bool:
        """Whether it has no default."""
        return self.default is PydanticUndefined


def toml_value(value: Any) -> str:
    """Return *value* as a TOML value."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, SecretStr):
        return '""'
    if isinstance(value, PurePath):
        value = str(value)
    if isinstance(value, str):
        return json.dumps(value)  # JSON's escapes are valid TOML
    if isinstance(value, list | tuple):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        items = ", ".join(
            f"{json.dumps(k)} = {toml_value(v)}" for k, v in value.items()
        )
        return "{ " + items + " }" if items else "{}"
    raise TypeError(f"no TOML for {value!r}")


def type_name(annotation: Any) -> str:
    """Return a readable name of the type *annotation*."""
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is Literal:
        return " | ".join(json.dumps(a) for a in args)
    if origin in (typing.Union, types.UnionType):
        names = [type_name(a) for a in args if a is not type(None)]
        return " | ".join(names) + (" | none" if type(None) in args else "")
    if origin in (list, tuple):
        return f"list of {type_name(args[0])}" if args else "list"
    if origin is dict:
        if not args or args[1] is Any:
            return "table"
        return f"table of {type_name(args[1])}"
    if annotation is SecretStr:
        return "secret string"
    if isinstance(annotation, type) and issubclass(annotation, PurePath):
        return "path"
    return {str: "string", int: "integer", float: "number", bool: "boolean"}.get(
        annotation, getattr(annotation, "__name__", str(annotation))
    )


def markdown(text: str | None) -> str:
    """Turn a docstring into one paragraph of Markdown."""
    text = re.sub(r"``([^`]+)``", r"`\1`", text or "")
    return " ".join(text.split())


def _default(field: FieldInfo) -> Any:
    if field.default_factory is not None:
        return field.default_factory()  # type: ignore[call-arg]
    return field.default


def _model_of(annotation: Any) -> type[BaseModel] | None:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


def _walk(
    model: type[BaseModel], key: str, env: str, flag: str, table: str
) -> Iterator[Option]:
    for name, field in model.model_fields.items():
        annotation = field.annotation
        sub = _model_of(annotation)
        dotted, variable = f"{key}{name}", f"{env}{name.upper()}"
        option = f"{flag}{name.replace('_', '-')}"
        if sub is not None:
            yield from _walk(sub, f"{dotted}.", f"{variable}__", f"{option}.", table)
            continue
        if typing.get_origin(annotation) is dict:
            entry = _model_of(typing.get_args(annotation)[1])
            if entry is not None:
                yield from _walk(
                    entry,
                    f"{dotted}.<name>.",
                    f"{variable}__<NAME>__",
                    f"{option} (JSON, the whole table)",
                    name,
                )
                continue
        yield Option(
            key=dotted,
            env=variable,
            flag=flag if table else option,
            type=type_name(annotation),
            default=_default(field),
            description=markdown(field.description),
            secret=SecretStr in (annotation, *typing.get_args(annotation)),
            table=table,
        )


def options() -> list[Option]:
    """Return every setting, in the order of `jobgate.config.Settings`."""
    return list(_walk(Settings, "", ENV_PREFIX, "--", ""))


# --- the reference page --------------------------------------------------------------


def _shown_default(option: Option) -> str:
    if option.required:
        return "required"
    if option.secret or option.default is None:
        return "unset"
    return f"`{toml_value(option.default)}`"


def reference_markdown() -> str:
    """Return the settings reference page, Markdown for the docs."""
    lines = [
        "# Settings reference",
        "",
        "<!-- Written by `python -m jobgate.settingsdoc`: `just docs` keeps",
        "     it current, a test fails when it isn't. Don't edit by hand. -->",
        "",
        "Every setting can be given in the TOML file, as an environment",
        "variable, or on the command line; the command line wins over the",
        "environment, which wins over secret files and the TOML file.",
        "Secrets also come from files named like their environment variable",
        "(see [Configuration](configuration.md#secrets)).",
        "",
    ]
    sections: dict[str, list[Option]] = {}
    for option in options():
        if option.table:
            section = f"[{option.table}.<name>]"
        elif "." in option.key:
            section = f"[{option.key.split('.')[0]}]"
        else:
            section = "General"
        sections.setdefault(section, []).append(option)
    for section, entries in sections.items():
        lines += [f"## {section}" if section == "General" else f"## `{section}`", ""]
        if entries[0].table:
            lines += [
                f"On the command line, `{entries[0].flag.split()[0]}` takes the",
                "whole table as JSON.",
                "",
            ]
        for option in entries:
            lines += [
                f"### `{option.key}`",
                "",
                option.description or "(no description)",
                "",
                "| | |",
                "|---|---|",
                f"| Type | {option.type} |",
                f"| Default | {_shown_default(option)} |",
                f"| Environment | `{option.env}` |",
            ]
            if not option.table:
                lines.append(f"| Command line | `{option.flag}` |")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --- a configuration file ------------------------------------------------------------


def comment(text: str, indent: str = "") -> list[str]:
    """Return *text* as wrapped TOML comment lines."""
    return [f"{indent}# {line}" for line in textwrap.wrap(text, 74)] or [f"{indent}#"]


def main(argv: list[str] | None = None) -> int:
    """Write the reference page to the file given, or print it."""
    args = sys.argv[1:] if argv is None else argv
    text = reference_markdown()
    if args:
        Path(args[0]).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
