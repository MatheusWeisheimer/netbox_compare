"""Command templates: text templates with named parameters, filled in at run time.

A template is plain text with ``{name}`` placeholders, e.g. ``display interface {interface}``.
Every placeholder must be a declared parameter and every declared parameter must be used.
Parameters are declared as a list::

    [{"name": "interface", "description": "...", "pattern": "[A-Za-z0-9/.-]+",
      "choices": ["a", "b"], "default": "..."}]

Only ``name`` is required. A parameter without a ``default`` must be given. Because a command
goes to a live device and may be started by an agent, values are validated, not escaped:
a value must match the parameter's ``choices``, or its ``pattern`` (default
:data:`DEFAULT_PATTERN`: letters, digits and ``_ . : / @ -``), is at most
:data:`MAX_VALUE_LENGTH` long, and never contains a control character, whatever the pattern says.

This module has no Django import, so it can be tested without NetBox.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

DEFAULT_PATTERN = r"[A-Za-z0-9_.:/@-]+"
MAX_VALUE_LENGTH = 128
MAX_COMMAND_LENGTH = 1000

_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_NAME = re.compile(r"[a-z][a-z0-9_]*")
_PARAM_KEYS = {"name", "description", "pattern", "choices", "default"}


class CommandError(ValueError):
    """The template, its parameters or the given arguments are invalid."""


def placeholders(template: str) -> list[str]:
    """Placeholder names in order of first use. Raises for an unbalanced or invalid one."""
    stripped = _PLACEHOLDER.sub("", template)
    if "{" in stripped or "}" in stripped:
        raise CommandError("The template has an unbalanced brace.")
    names: list[str] = []
    for name in _PLACEHOLDER.findall(template):
        if not _NAME.fullmatch(name):
            raise CommandError(
                f"Invalid placeholder {{{name}}}: use lowercase letters, digits and underscores."
            )
        if name not in names:
            names.append(name)
    return names


def validate_parameters(raw: Any) -> list[dict[str, Any]]:
    """Check the parameter declarations and return them normalized."""
    if not isinstance(raw, list):
        raise CommandError("Parameters must be a list.")
    out, seen = [], set()
    for entry in raw:
        if not isinstance(entry, Mapping):
            raise CommandError("Each parameter must be an object.")
        if unknown := sorted(set(entry) - _PARAM_KEYS):
            raise CommandError(f"Unknown parameter keys: {unknown}")
        name = entry.get("name")
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise CommandError(
                f"Invalid parameter name {name!r}: use lowercase letters, digits and underscores."
            )
        if name in seen:
            raise CommandError(f"Parameter {name!r} is declared twice.")
        seen.add(name)
        param: dict[str, Any] = {"name": name, "description": str(entry.get("description", ""))}
        choices = entry.get("choices")
        if choices is not None:
            if (
                not isinstance(choices, list)
                or not choices
                or not all(isinstance(c, str) and c for c in choices)
            ):
                raise CommandError(f"{name}: choices must be a non-empty list of strings.")
            param["choices"] = choices
        pattern = entry.get("pattern")
        if pattern is not None:
            if not isinstance(pattern, str) or not pattern:
                raise CommandError(f"{name}: pattern must be a non-empty string.")
            try:
                re.compile(pattern)
            except re.error as exc:
                raise CommandError(f"{name}: invalid pattern ({exc}).") from exc
            param["pattern"] = pattern
        if "default" in entry:
            param["default"] = entry["default"]
        out.append(param)
    for param in out:  # a default must itself be an acceptable value
        if "default" in param:
            param["default"] = check_value(param, param["default"])
    return out


def validate_template(template: str, parameters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Check ``template`` against the declared parameters; return the normalized parameters."""
    if not isinstance(template, str) or not template.strip():
        raise CommandError("The template is empty.")
    if any(ord(c) < 32 or ord(c) == 127 for c in template):
        raise CommandError("The template must be a single line without control characters.")
    declared = validate_parameters(parameters)
    used = placeholders(template)
    names = [p["name"] for p in declared]
    if missing := [n for n in used if n not in names]:
        raise CommandError(f"Placeholders without a declared parameter: {missing}")
    if unused := [n for n in names if n not in used]:
        raise CommandError(f"Declared parameters not used in the template: {unused}")
    return declared


def check_value(param: Mapping[str, Any], value: Any) -> str:
    """Return ``value`` as text if it is acceptable for ``param``; raise otherwise."""
    name = param["name"]
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise CommandError(f"{name}: give a text or a number.")
    text = str(value)
    if not text or len(text) > MAX_VALUE_LENGTH:
        raise CommandError(f"{name}: must have 1 to {MAX_VALUE_LENGTH} characters.")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise CommandError(f"{name}: control characters are not allowed.")
    if "choices" in param:
        if text not in param["choices"]:
            raise CommandError(f"{name}: must be one of {param['choices']}.")
    elif not re.fullmatch(param.get("pattern", DEFAULT_PATTERN), text):
        raise CommandError(f"{name}: value {text!r} is not allowed.")
    return text


def resolve_arguments(
    parameters: list[dict[str, Any]], arguments: Mapping[str, Any] | None
) -> dict[str, str]:
    """Validated argument values for every parameter, defaults filled in."""
    arguments = dict(arguments or {})
    declared = {p["name"] for p in parameters}
    if unknown := sorted(set(arguments) - declared):
        raise CommandError(f"Unknown arguments: {unknown}")
    out = {}
    for param in parameters:
        name = param["name"]
        if name in arguments:
            out[name] = check_value(param, arguments[name])
        elif "default" in param:
            out[name] = param["default"]
        else:
            raise CommandError(f"{name}: required.")
    return out


def render(template: str, parameters: list[dict[str, Any]], arguments: Mapping[str, Any]) -> str:
    """The command to send: ``template`` with validated ``arguments`` filled in."""
    values = resolve_arguments(parameters, arguments)
    command = _PLACEHOLDER.sub(lambda m: values[m.group(1)], template)
    if len(command) > MAX_COMMAND_LENGTH:
        raise CommandError(f"The command is longer than {MAX_COMMAND_LENGTH} characters.")
    return command
