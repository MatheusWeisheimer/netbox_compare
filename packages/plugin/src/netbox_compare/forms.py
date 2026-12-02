from dcim.models import Device, Platform
from django import forms
from django.utils.translation import gettext_lazy as _
from extras.models import Tag
from netbox.forms import NetBoxModelFilterSetForm, PrimaryModelFilterSetForm, PrimaryModelForm
from utilities.forms import BOOLEAN_WITH_BLANK_CHOICES
from utilities.forms.fields import (
    CommentField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    TagFilterField,
)
from utilities.forms.rendering import FieldSet, InlineFields
from utilities.forms.widgets import DateTimePicker

from netbox_compare.choices import (
    CommandRunStatusChoices,
    ComparisonStatusChoices,
    ObjectTypeChoices,
    RecurrenceChoices,
    SeverityChoices,
)
from netbox_compare.commands import MAX_VALUE_LENGTH
from netbox_compare.models import (
    CommandRun,
    CommandTemplate,
    Comparison,
    ComparisonPolicy,
    ComparisonRun,
    ComparisonSchedule,
)
from netbox_compare.policy import DEFAULT_POLICY, validate_policy_fields
from netbox_compare_core import FIELDS, FieldKind


def _suffix(path: str) -> str:
    return path.replace(".", "__")


def enabled_field_name(path: str) -> str:
    """Form field enabling the comparison of canonical field ``path`` (``interface.mtu``)."""
    return "enabled__" + _suffix(path)


def severity_field_name(path: str) -> str:
    """Form field holding the severity of divergences on canonical field ``path``."""
    return "severity__" + _suffix(path)


def policy_field_label(spec) -> str:
    if spec.key:
        return _("Presence")
    return spec.label


def policy_field_help(spec) -> str:
    if spec.key:
        return _("Compare: report objects found on only one side")
    if spec.kind == FieldKind.CONFIG:
        return _("Compare (configuration attribute)")
    return _("Compare (read-only fact)")


class ComparisonPolicyForm(PrimaryModelForm):
    """Per canonical field: a checkbox to compare it, and the severity of its divergences."""

    comments = CommentField()

    class Meta:
        model = ComparisonPolicy
        fields = ("name", "description", "is_default", "owner", "tags", "comments")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            try:
                current = validate_policy_fields(self.instance.fields)
            except ValueError:
                current = {}
        else:
            current = {p: {"enabled": True, "severity": s} for p, s in DEFAULT_POLICY.items()}
        groups = []
        for object_type, label in ObjectTypeChoices:
            rows = []
            for path, spec in FIELDS.items():
                if spec.object_type != object_type:
                    continue
                entry = current.get(path) or {}
                self.fields[enabled_field_name(path)] = forms.BooleanField(
                    required=False,
                    label=policy_field_help(spec),
                    initial=entry.get("enabled", False),
                )
                self.fields[severity_field_name(path)] = forms.ChoiceField(
                    choices=SeverityChoices,
                    label=_("Severity of divergences"),
                    initial=entry.get("severity") or DEFAULT_POLICY.get(path, "medium"),
                )
                rows.append(
                    InlineFields(
                        enabled_field_name(path),
                        severity_field_name(path),
                        label=policy_field_label(spec),
                    )
                )
            groups.append(FieldSet(*rows, name=label))
        self.fieldsets = (
            FieldSet("name", "description", "is_default", "tags", name=_("Policy")),
            *groups,
        )

    def clean(self):
        super().clean()
        cleaned = self.cleaned_data
        self.instance.fields = {
            path: {
                "enabled": bool(cleaned.get(enabled_field_name(path))),
                # A missing severity is reported on its own field; keep the default meanwhile.
                "severity": cleaned.get(severity_field_name(path))
                or DEFAULT_POLICY.get(path, "medium"),
            }
            for path in FIELDS
        }
        return cleaned


class ComparisonPolicyFilterForm(PrimaryModelFilterSetForm):
    model = ComparisonPolicy
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("is_default"),
        FieldSet("owner_group_id", "owner_id", name=_("Ownership")),
    )
    is_default = forms.NullBooleanField(
        required=False,
        label=_("Default"),
        widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES),
    )
    tag = TagFilterField(model)


class ComparisonScheduleForm(PrimaryModelForm):
    policy = DynamicModelChoiceField(queryset=ComparisonPolicy.objects.all(), label=_("Policy"))
    devices = DynamicModelMultipleChoiceField(
        queryset=Device.objects.all(), required=False, label=_("Devices")
    )
    device_tags = DynamicModelMultipleChoiceField(
        queryset=Tag.objects.all(),
        required=False,
        label=_("Device tags"),
        help_text=_(
            "Every device with one of these tags when a run starts is included, as long as its "
            "credentials can be resolved."
        ),
    )
    notifications = forms.MultipleChoiceField(
        choices=(),
        required=False,
        label=_("Notifications"),
        help_text=_(
            "Notification modules that receive the result of each run. They are configured in "
            "the plugin settings (PLUGINS_CONFIG)."
        ),
    )
    comments = CommentField()

    fieldsets = (
        FieldSet("name", "description", "enabled", "policy", "tags", name=_("Scheduled job")),
        FieldSet("devices", "device_tags", name=_("Devices")),
        FieldSet("start_time", "recurrence", name=_("Timing")),
        FieldSet("notifications", name=_("Notifications")),
    )

    class Meta:
        model = ComparisonSchedule
        fields = (
            "name",
            "description",
            "enabled",
            "policy",
            "devices",
            "device_tags",
            "start_time",
            "recurrence",
            "notifications",
            "owner",
            "tags",
            "comments",
        )
        widgets = {"start_time": DateTimePicker()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from netbox_compare.modules import configured_notification_names

        self.fields["notifications"].choices = [(n, n) for n in configured_notification_names()]

    def clean(self):
        super().clean()
        if not self.cleaned_data.get("devices") and not self.cleaned_data.get("device_tags"):
            raise forms.ValidationError(_("Select at least one device or device tag."))
        return self.cleaned_data


class ComparisonScheduleFilterForm(PrimaryModelFilterSetForm):
    model = ComparisonSchedule
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("enabled", "recurrence", "policy_id"),
        FieldSet("owner_group_id", "owner_id", name=_("Ownership")),
    )
    enabled = forms.NullBooleanField(
        required=False,
        label=_("Enabled"),
        widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES),
    )
    recurrence = forms.MultipleChoiceField(
        choices=RecurrenceChoices, required=False, label=_("Repeats")
    )
    policy_id = DynamicModelMultipleChoiceField(
        queryset=ComparisonPolicy.objects.all(), required=False, label=_("Policy")
    )
    tag = TagFilterField(model)


class ComparisonRunFilterForm(NetBoxModelFilterSetForm):
    model = ComparisonRun
    fieldsets = (FieldSet("q", "filter_id", "tag"), FieldSet("schedule_id", "policy_id"))
    schedule_id = DynamicModelMultipleChoiceField(
        queryset=ComparisonSchedule.objects.all(), required=False, label=_("Scheduled job")
    )
    policy_id = DynamicModelMultipleChoiceField(
        queryset=ComparisonPolicy.objects.all(), required=False, label=_("Policy")
    )
    tag = TagFilterField(model)


class ComparisonFilterForm(NetBoxModelFilterSetForm):
    model = Comparison
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("device_id", "policy_id", "run_id", "status"),
    )
    run_id = DynamicModelMultipleChoiceField(
        queryset=ComparisonRun.objects.all(), required=False, label=_("Scheduled job result")
    )
    device_id = DynamicModelMultipleChoiceField(
        queryset=Device.objects.all(), required=False, label=_("Device")
    )
    policy_id = DynamicModelMultipleChoiceField(
        queryset=ComparisonPolicy.objects.all(), required=False, label=_("Policy")
    )
    status = forms.MultipleChoiceField(
        choices=ComparisonStatusChoices, required=False, label=_("Status")
    )
    tag = TagFilterField(model)


class CommandTemplateForm(PrimaryModelForm):
    comments = CommentField()
    platforms = DynamicModelMultipleChoiceField(
        queryset=Platform.objects.all(),
        required=False,
        help_text=_("Only devices of these platforms can run it. Empty: any platform."),
    )

    class Meta:
        model = CommandTemplate
        fields = (
            "name",
            "description",
            "command",
            "parameters",
            "platforms",
            "mcp_enabled",
            "owner",
            "tags",
            "comments",
        )
        help_texts = {
            "parameters": _(
                'JSON list, one entry per {placeholder}: {"name": "interface", '
                '"description": "...", "pattern": "regex", "choices": ["a", "b"], '
                '"default": "..."}. Only "name" is required. Without "choices" or "pattern", a '
                "value may only have letters, digits and _ . : / @ -"
            ),
        }

    fieldsets = (
        FieldSet("name", "description", "command", "parameters", "platforms", "tags"),
        FieldSet("mcp_enabled", name=_("Agent access")),
    )


class CommandTemplateFilterForm(PrimaryModelFilterSetForm):
    model = CommandTemplate
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("mcp_enabled"),
        FieldSet("owner_group_id", "owner_id", name=_("Ownership")),
    )
    mcp_enabled = forms.NullBooleanField(
        required=False,
        label=_("Available to MCP"),
        widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES),
    )
    tag = TagFilterField(model)


class CommandRunFilterForm(NetBoxModelFilterSetForm):
    model = CommandRun
    fieldsets = (
        FieldSet("q", "filter_id", "tag"),
        FieldSet("template_id", "device_id", "status"),
    )
    template_id = DynamicModelMultipleChoiceField(
        queryset=CommandTemplate.objects.all(), required=False, label=_("Command")
    )
    device_id = DynamicModelMultipleChoiceField(
        queryset=Device.objects.all(), required=False, label=_("Device")
    )
    status = forms.MultipleChoiceField(
        choices=CommandRunStatusChoices, required=False, label=_("Status")
    )
    tag = TagFilterField(model)


class RunCommandForm(forms.Form):
    """Pick a device and fill in a command template's parameters."""

    device = DynamicModelChoiceField(queryset=Device.objects.all(), label=_("Device"))

    def __init__(self, *args, template, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.template = template
        self.fields["device"].queryset = Device.objects.restrict(user, "view")
        for param in template.parameters:
            choices = param.get("choices")
            kwargs = {
                "label": param["name"],
                "required": "default" not in param,
                "help_text": param.get("description", ""),
                "initial": param.get("default"),
            }
            if choices:
                self.fields["arg__" + param["name"]] = forms.ChoiceField(
                    choices=[(c, c) for c in choices], **kwargs
                )
            else:
                self.fields["arg__" + param["name"]] = forms.CharField(
                    max_length=MAX_VALUE_LENGTH, **kwargs
                )

    def arguments(self) -> dict[str, str]:
        """Values the user filled in; parameters left blank use their default."""
        return {
            p["name"]: self.cleaned_data["arg__" + p["name"]]
            for p in self.template.parameters
            if self.cleaned_data.get("arg__" + p["name"])
        }
