"""Discovery of pluggable modules through entry points.

Entry points are listed at startup; a module's code is only imported when it is first used.
Concrete modules are never imported by name.

Connection and credentials modules are tried in priority order: the configuration file's,
overridden by the order saved from the modules page. The saved order is read on every lookup,
so a change applies to the web server and the worker without a restart.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from importlib.metadata import EntryPoint, entry_points

from netbox.plugins import get_plugin_config

from netbox_compare.priority import apply_order, move
from netbox_compare_core import (
    ConnectionModule,
    CredentialsProvider,
    NotificationModule,
    PlatformCapabilities,
    entrypoints,
)

logger = logging.getLogger(__name__)

GROUPS = (entrypoints.CONNECTIONS, entrypoints.CREDENTIALS, entrypoints.NOTIFICATIONS)

_available: dict[str, dict[str, EntryPoint]] = {}
_loaded: dict[str, list[ConfiguredModule]] = {}
_lock = threading.Lock()

# Module types whose order matters, by plugin setting. Schedules pick notifications by name.
PRIORITIZED = {"connections": entrypoints.CONNECTIONS, "credentials": entrypoints.CREDENTIALS}


@dataclass(frozen=True)
class ConfiguredModule:
    """One entry of the plugin config: either ``instance`` or ``error`` is set."""

    name: str
    instance: object | None = None
    error: str = ""


def discover() -> dict[str, dict[str, EntryPoint]]:
    """List installed modules per group without importing them."""
    _available.clear()
    for group in GROUPS:
        _available[group] = {ep.name: ep for ep in entry_points(group=group)}
        logger.debug("netbox_compare %s: %s", group, sorted(_available[group]))
    return _available


def available(group: str) -> dict[str, EntryPoint]:
    if not _available:
        discover()
    return _available.get(group, {})


def _configured(group: str, setting: str, base: type) -> list[ConfiguredModule]:
    """Instantiate the modules listed in plugin setting ``setting``, once per process, in
    config order. Misconfigured modules are logged and keep their error."""
    if group in _loaded:
        return _loaded[group]
    with _lock:
        if group in _loaded:
            return _loaded[group]
        installed = available(group)
        modules: list[ConfiguredModule] = []
        for entry in get_plugin_config("netbox_compare", setting) or []:
            name = entry.get("module")
            ep = installed.get(name)
            if ep is None:
                logger.error(
                    "%s module %r is configured but not installed (installed: %s)",
                    setting,
                    name,
                    sorted(installed),
                )
                modules.append(ConfiguredModule(str(name), error="Not installed"))
                continue
            try:
                cls = ep.load()
                if not (isinstance(cls, type) and issubclass(cls, base)):
                    raise TypeError(f"{ep.value} is not a {base.__name__} subclass")
                modules.append(ConfiguredModule(name, cls(entry.get("config") or {})))
            except Exception as exc:
                logger.error("Could not load %s module %r: %s", setting, name, exc)
                modules.append(ConfiguredModule(name, error=f"{type(exc).__name__}: {exc}"))
        _loaded[group] = modules
        return modules


_BASES = {
    "connections": (entrypoints.CONNECTIONS, ConnectionModule),
    "credentials": (entrypoints.CREDENTIALS, CredentialsProvider),
    "notifications": (entrypoints.NOTIFICATIONS, NotificationModule),
}


def _saved_order(setting: str) -> list[str]:
    from netbox_compare.models import ModulePriority

    row = ModulePriority.objects.filter(kind=setting).first()
    return row.names if row else []


def configured_modules(setting: str) -> list[ConfiguredModule]:
    """The modules of plugin setting ``setting``, loaded or not, in priority order."""
    group, base = _BASES[setting]
    modules = _configured(group, setting, base)
    if setting not in PRIORITIZED:
        return modules
    return apply_order(modules, _saved_order(setting), lambda module: module.name)


def move_module(setting: str, name: str, up: bool) -> None:
    """Move a module one step in the priority order and save the result."""
    from netbox_compare.models import ModulePriority

    if setting not in PRIORITIZED:
        raise ValueError(f"{setting!r} modules have no priority")
    names = move([module.name for module in configured_modules(setting)], name, up)
    ModulePriority.objects.update_or_create(kind=setting, defaults={"names": names})


def _instances(setting: str) -> list[tuple[str, object]]:
    return [(m.name, m.instance) for m in configured_modules(setting) if m.instance is not None]


def get_credentials_providers() -> list[tuple[str, CredentialsProvider]]:
    return _instances("credentials")  # type: ignore[return-value]


def get_connection_modules() -> list[tuple[str, ConnectionModule]]:
    return _instances("connections")  # type: ignore[return-value]


def get_notification_modules() -> list[tuple[str, NotificationModule]]:
    return _instances("notifications")  # type: ignore[return-value]


def notification_module(name: str) -> NotificationModule | None:
    return dict(get_notification_modules()).get(name)


def configured_notification_names() -> list[str]:
    """Names of the notification modules listed in the plugin config, in config order,
    whether or not they loaded (a module that fails to load is reported at delivery)."""
    return [e.get("module") for e in get_plugin_config("netbox_compare", "notifications") or []]


def connection_for_platform(
    platform: str | None,
) -> tuple[str, ConnectionModule, PlatformCapabilities] | None:
    """The highest-priority connection module that declares ``platform`` (a slug)."""
    if not platform:
        return None
    for name, module in get_connection_modules():
        try:
            capabilities = module.capabilities()
        except Exception as exc:
            logger.error("Connection module %r failed to declare capabilities: %s", name, exc)
            continue
        if platform in capabilities:
            return name, module, capabilities[platform]
    return None
