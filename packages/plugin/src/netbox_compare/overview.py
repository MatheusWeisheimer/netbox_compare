"""What the modules page shows. Only configured modules are imported."""

from __future__ import annotations

import logging

from django.utils.translation import gettext_lazy as _

from netbox_compare.modules import PRIORITIZED, available, configured_modules
from netbox_compare_core import FIELDS, entrypoints

logger = logging.getLogger(__name__)

SECTIONS = (
    ("connections", entrypoints.CONNECTIONS, _("Connection modules")),
    ("credentials", entrypoints.CREDENTIALS, _("Credentials modules")),
    ("notifications", entrypoints.NOTIFICATIONS, _("Notification modules")),
)


def _package(entry_point) -> str:
    dist = getattr(entry_point, "dist", None)
    return f"{dist.name} {dist.version}" if dist else ""


def _declared(name: str, instance, method: str) -> tuple[dict, str]:
    try:
        return dict(getattr(instance, method)()), ""
    except Exception as exc:
        logger.error("Module %r failed in %s(): %s", name, method, exc)
        return {}, f"{method}() failed: {type(exc).__name__}"


def _platforms(capabilities: dict) -> list[dict]:
    """One row per declared platform."""
    return [
        {
            "slug": slug,
            "readable": [str(s.label) for f, s in FIELDS.items() if f in declared.readable],
            "writable": [str(s.label) for f, s in FIELDS.items() if f in declared.writable],
            "exec_commands": declared.exec_commands,
        }
        for slug, declared in sorted(capabilities.items())
    ]


def sections() -> list[dict]:
    out = []
    for setting, group, title in SECTIONS:
        installed = available(group)
        configured = configured_modules(setting)
        rows = []
        for position, module in enumerate(configured):
            row = {
                "name": module.name,
                "package": _package(installed.get(module.name)),
                "configured": True,
                "error": module.error,
                "settings": {},
                "platforms": [],
                "first": position == 0,
                "last": position == len(configured) - 1,
            }
            if module.instance is not None:
                row["settings"], row["error"] = _declared(
                    module.name, module.instance, "public_settings"
                )
                if setting == "connections":
                    capabilities, error = _declared(module.name, module.instance, "capabilities")
                    row["platforms"] = _platforms(capabilities)
                    row["error"] = row["error"] or error
            row["loaded"] = module.instance is not None
            rows.append(row)
        names = {module.name for module in configured}
        rows += [
            {"name": name, "package": _package(ep), "configured": False}
            for name, ep in sorted(installed.items())
            if name not in names
        ]
        out.append(
            {"setting": setting, "title": title, "ordered": setting in PRIORITIZED, "rows": rows}
        )
    return out
