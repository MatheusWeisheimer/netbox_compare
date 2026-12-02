"""Run one comparison: NetBox -> canonical, device -> canonical, diff, persist."""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from netbox_compare.choices import CommandRunStatusChoices, ComparisonStatusChoices
from netbox_compare.commands import CommandError, render
from netbox_compare.credentials import resolve_credentials
from netbox_compare.diff import compare, validate_policy
from netbox_compare.documented import documented_snapshot
from netbox_compare.models import CommandRun, CommandTemplate, Comparison, Divergence
from netbox_compare.modules import connection_for_platform
from netbox_compare_core import ConnectionModuleError, CredentialsError

logger = logging.getLogger(__name__)


class ComparisonError(Exception):
    """An expected failure; the message is shown in the report."""


def run_comparison(comparison: Comparison, log: logging.Logger = logger) -> Comparison:
    comparison.status = ComparisonStatusChoices.RUNNING
    comparison.started = timezone.now()
    comparison.error = ""
    comparison.save()
    try:
        _run(comparison, log)
    except Exception as exc:
        expected = isinstance(exc, ComparisonError | ConnectionModuleError | CredentialsError)
        if not expected:
            log.exception("Comparison %s crashed", comparison.pk)
        comparison.status = ComparisonStatusChoices.FAILED
        comparison.error = str(exc) if expected else f"Internal error: {type(exc).__name__}: {exc}"
        comparison.completed = timezone.now()
        comparison.save()
        raise
    return comparison


def _run(comparison: Comparison, log: logging.Logger) -> None:
    device = comparison.device
    platform = device.platform.slug if device.platform else None
    comparison.platform = platform or ""
    if not platform:
        raise ComparisonError(f"Device {device} has no platform")

    selected = connection_for_platform(platform)
    if selected is None:
        raise ComparisonError(f"No connection module declares platform {platform!r}")
    module_name, module, capabilities = selected
    comparison.connection_module = module_name

    if comparison.policy is None:
        raise ComparisonError("The comparison policy was deleted before the comparison ran")
    policy = validate_policy(comparison.policy.considered_fields)
    comparison.policy_fields = policy
    requested = sorted(f for f in policy if f in capabilities.readable)
    log.info("Using connection module %r; requesting %d fields", module_name, len(requested))

    credentials = resolve_credentials(device)
    if credentials is None:
        raise ComparisonError(f"No credentials module resolved device {device}")

    documented = documented_snapshot(device)
    with module.open(platform, credentials) as session:
        observed = session.read(requested)
    # Never trust a module to return only what was asked for.
    observed = observed.restrict(requested)

    result = compare(documented, observed, policy, readable=capabilities.readable)
    log.info(
        "%d matches, %d divergences, %d not comparable",
        result.matches,
        len(result.divergences),
        len(result.not_comparable),
    )

    with transaction.atomic():
        comparison.divergences.all().delete()
        Divergence.objects.bulk_create(
            Divergence(
                comparison=comparison,
                object_type=d.object_type,
                object_key=d.key,
                kind=d.kind,
                field=d.field,
                severity=d.severity,
                documented=d.documented,
                observed=d.observed,
            )
            for d in result.divergences
        )
        comparison.not_comparable = [
            {"field": nc.field, "reason": nc.reason.value, "keys": list(nc.keys)}
            for nc in result.not_comparable
        ]
        comparison.match_count = result.matches
        comparison.divergence_count = len(result.divergences)
        comparison.status = ComparisonStatusChoices.COMPLETED
        comparison.completed = timezone.now()
        comparison.save()


#
# Command templates
#

MAX_OUTPUT = 1024 * 1024  # characters kept in the audit record


class CommandRunError(Exception):
    """An expected failure to run a command template; the message is shown in the record."""


def check_runnable(template: CommandTemplate, device):
    """The device's ``(module name, module, capabilities)``, or raise
    :class:`CommandRunError` if ``template`` cannot run on it."""
    platform = device.platform.slug if device.platform else None
    if not platform:
        raise CommandRunError(f"Device {device} has no platform")
    allowed = list(template.platforms.values_list("slug", flat=True))
    if allowed and platform not in allowed:
        raise CommandRunError(
            f"Command template {template} is not available on platform {platform!r}"
        )
    selected = connection_for_platform(platform)
    if selected is None:
        raise CommandRunError(f"No connection module declares platform {platform!r}")
    if not selected[2].exec_commands:
        raise CommandRunError(
            f"The connection module {selected[0]!r} does not support command execution on "
            f"{platform!r}"
        )
    return selected


def build_command_run(template: CommandTemplate, device, user, arguments) -> CommandRun:
    """Validate and build the (unsaved) audit record. Raises ``CommandError`` for bad arguments
    and :class:`CommandRunError` if the template cannot run on the device."""
    check_runnable(template, device)
    # render() validates the arguments against the declared parameters.
    rendered = render(template.command, template.parameters, arguments)
    return CommandRun(
        template=template,
        template_name=template.name,
        device=device,
        device_name=device.name or str(device),
        arguments=dict(arguments or {}),
        rendered_command=rendered,
        requested_by=user if getattr(user, "pk", None) else None,
        requested_by_name=getattr(user, "username", "") or "",
    )


def run_command(run: CommandRun, log: logging.Logger = logger) -> CommandRun:
    """Send ``run.rendered_command`` to the device and record the output. The command sent is
    the one stored when the run was requested, never re-rendered."""
    run.status = CommandRunStatusChoices.RUNNING
    run.started = timezone.now()
    run.error = ""
    run.save()
    try:
        if run.template is None or run.device is None:
            raise CommandRunError(
                "The command template or the device was deleted before the run started"
            )
        module_name, module, _ = check_runnable(run.template, run.device)
        platform = run.device.platform.slug
        run.platform, run.connection_module = platform, module_name
        credentials = resolve_credentials(run.device)
        if credentials is None:
            raise CommandRunError(f"No credentials module resolved device {run.device}")
        log.info("Running %r on %s through %r", run.template_name, run.device_name, module_name)
        with module.open(platform, credentials) as session:
            output = session.execute(run.rendered_command)
        text = output if isinstance(output, str) else str(output)
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + f"\n[output truncated at {MAX_OUTPUT} characters]"
        run.output = text
        run.status = CommandRunStatusChoices.COMPLETED
    except Exception as exc:
        expected = isinstance(
            exc, CommandRunError | CommandError | ConnectionModuleError | CredentialsError
        )
        if not expected:
            log.exception("Command run %s crashed", run.pk)
        run.status = CommandRunStatusChoices.FAILED
        run.error = str(exc) if expected else f"Internal error: {type(exc).__name__}: {exc}"
        raise
    finally:
        run.completed = timezone.now()
        run.save()
    return run
