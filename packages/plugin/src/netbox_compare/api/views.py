from dcim.models import Device
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count
from netbox.api.viewsets import NetBoxModelViewSet, NetBoxReadOnlyModelViewSet
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from netbox_compare.api.serializers import (
    CommandRunSerializer,
    CommandTemplateSerializer,
    ComparisonPolicySerializer,
    ComparisonRunSerializer,
    ComparisonScheduleSerializer,
    ComparisonSerializer,
)
from netbox_compare.commands import CommandError
from netbox_compare.filtersets import (
    CommandRunFilterSet,
    CommandTemplateFilterSet,
    ComparisonFilterSet,
    ComparisonPolicyFilterSet,
    ComparisonRunFilterSet,
    ComparisonScheduleFilterSet,
)
from netbox_compare.models import (
    CommandRun,
    CommandTemplate,
    Comparison,
    ComparisonPolicy,
    ComparisonRun,
    ComparisonSchedule,
)
from netbox_compare.modules import connection_for_platform
from netbox_compare.policy import default_policy
from netbox_compare.runner import CommandRunError


class ComparisonPolicyViewSet(NetBoxModelViewSet):
    queryset = ComparisonPolicy.objects.annotate(comparison_count=Count("comparisons"))
    serializer_class = ComparisonPolicySerializer
    filterset_class = ComparisonPolicyFilterSet


class ComparisonViewSet(NetBoxReadOnlyModelViewSet):
    queryset = Comparison.objects.select_related("device", "policy").prefetch_related(
        "divergences", "tags"
    )
    serializer_class = ComparisonSerializer
    filterset_class = ComparisonFilterSet

    @action(detail=False, methods=["post"], url_path="queue")
    def queue(self, request):
        """Queue a comparison of one device (same as the device page button).

        Body: ``{"device": <id>, "policy": <id, optional: the default policy if omitted>}``.
        Needs the ``add_comparison`` permission. Returns the queued comparison (HTTP 201).
        Detects and reports only; fixes are never applied through the API.
        """
        if not request.user.has_perm("netbox_compare.add_comparison"):
            raise PermissionDenied
        body = request.data
        device_id, policy_id = body.get("device"), body.get("policy")
        if not isinstance(device_id, int) or isinstance(device_id, bool):
            raise serializers.ValidationError({"device": "Give the device ID (an integer)."})
        device = Device.objects.restrict(request.user, "view").filter(pk=device_id).first()
        if device is None:
            raise serializers.ValidationError({"device": "No such device."})
        platform = device.platform.slug if device.platform else None
        if connection_for_platform(platform) is None:
            raise serializers.ValidationError(
                {"device": f"No connection module declares platform {platform or '(none)'}."}
            )

        policies = ComparisonPolicy.objects.restrict(request.user, "view")
        if policy_id is None:
            policy = default_policy()
            if policy is not None and not policies.filter(pk=policy.pk).exists():
                policy = None
            if policy is None:
                raise serializers.ValidationError(
                    {"policy": "There is no default policy: give a policy ID."}
                )
        else:
            if not isinstance(policy_id, int) or isinstance(policy_id, bool):
                raise serializers.ValidationError({"policy": "Give the policy ID (an integer)."})
            policy = policies.filter(pk=policy_id).first()
            if policy is None:
                raise serializers.ValidationError({"policy": "No such policy."})

        from netbox_compare.jobs import enqueue_comparison

        try:
            comparison = enqueue_comparison(device, request.user, policy)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages) from exc
        data = ComparisonSerializer(comparison, context=self.get_serializer_context()).data
        return Response(data, status=201)


class ComparisonScheduleViewSet(NetBoxModelViewSet):
    queryset = (
        ComparisonSchedule.objects.select_related("policy")
        .prefetch_related("devices", "device_tags", "tags")
        .annotate(run_count=Count("runs"))
    )
    serializer_class = ComparisonScheduleSerializer
    filterset_class = ComparisonScheduleFilterSet


class ComparisonRunViewSet(NetBoxReadOnlyModelViewSet):
    queryset = ComparisonRun.objects.select_related("schedule", "policy").prefetch_related(
        "comparisons__device",
        "comparisons__policy",
        "comparisons__divergences",
        "deliveries",
        "tags",
    )
    serializer_class = ComparisonRunSerializer
    filterset_class = ComparisonRunFilterSet


class CommandTemplateViewSet(NetBoxModelViewSet):
    queryset = CommandTemplate.objects.annotate(run_count=Count("runs")).prefetch_related(
        "platforms", "tags"
    )
    serializer_class = CommandTemplateSerializer
    filterset_class = CommandTemplateFilterSet


class CommandRunViewSet(NetBoxReadOnlyModelViewSet):
    """The audit log of command template runs. Read-only: records are created only by ``queue``
    (which writes the record before anything reaches the device) and cannot be edited or
    deleted through the API."""

    queryset = CommandRun.objects.select_related("template", "device", "requested_by", "job")
    serializer_class = CommandRunSerializer
    filterset_class = CommandRunFilterSet

    @action(detail=False, methods=["post"], url_path="queue")
    def queue(self, request):
        """Queue a run of a command template on one device.

        Body: ``{"template": <id>, "device": <id>, "arguments": {name: value}}``. Needs
        ``add_commandrun``. The template is looked up with the user's *view* permission on command
        templates, so a token whose permission is constrained to ``{"mcp_enabled": true}``
        can only run templates enabled for MCP. Returns the queued run (HTTP 201); poll it for the
        output.
        """
        if not request.user.has_perm("netbox_compare.add_commandrun"):
            raise PermissionDenied
        body = request.data
        ids = {}
        for key in ("template", "device"):
            value = body.get(key)
            if not isinstance(value, int) or isinstance(value, bool):
                raise serializers.ValidationError({key: f"Give the {key} ID (an integer)."})
            ids[key] = value
        arguments = body.get("arguments", {})
        if not isinstance(arguments, dict):
            raise serializers.ValidationError({"arguments": "Give an object {name: value}."})
        template = (
            CommandTemplate.objects.restrict(request.user, "view")
            .filter(pk=ids["template"])
            .first()
        )
        if template is None:
            raise serializers.ValidationError({"template": "No such command template."})
        device = (
            Device.objects.restrict(request.user, "view")
            .select_related("platform")
            .filter(pk=ids["device"])
            .first()
        )
        if device is None:
            raise serializers.ValidationError({"device": "No such device."})

        from netbox_compare.jobs import enqueue_command_run

        try:
            run = enqueue_command_run(template, device, request.user, arguments)
        except (CommandError, CommandRunError) as exc:
            raise serializers.ValidationError(str(exc)) from exc
        data = CommandRunSerializer(run, context=self.get_serializer_context()).data
        return Response(data, status=201)
