"""Integration tests for command templates, against a real NetBox.

Run from the NetBox directory, with the repo's sources first on the path (the venv may hold an
older installed copy of the plugin)::

    cd /opt/netbox/netbox
    PYTHONPATH=<repo>/packages/plugin:<repo>/packages/plugin/src:<repo>/packages/core/src \
        /opt/netbox/venv/bin/python manage.py test netbox_tests --keepdb

They create a throwaway ``test_*`` database; the development data is not touched.
"""

from unittest import mock

from dcim.models import Platform
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from rest_framework.test import APIClient
from users.constants import TOKEN_PREFIX
from users.models import ObjectPermission, Token
from utilities.testing import create_test_device

from netbox_compare.choices import CommandRunStatusChoices
from netbox_compare.jobs import enqueue_command_run
from netbox_compare.models import CommandRun, CommandTemplate
from netbox_compare.runner import CommandRunError, run_command
from netbox_compare_core import (
    ConnectionModule,
    ConnectionModuleError,
    Credentials,
    PlatformCapabilities,
    Session,
)

User = get_user_model()


class FakeSession(Session):
    sent: list[str] = []
    output = "cpu 3%"

    def read(self, fields):
        raise NotImplementedError

    def execute(self, command):
        FakeSession.sent.append(command)
        if self.output is None:
            raise ConnectionModuleError("boom")
        return self.output


class FakeModule(ConnectionModule):
    def capabilities(self):
        return {
            "vrp": PlatformCapabilities(readable=frozenset(), exec_commands=True),
            "readonly": PlatformCapabilities(readable=frozenset(), exec_commands=False),
        }

    def open(self, platform, credentials):
        return FakeSession()


def patched():
    module = FakeModule({})
    selected = lambda platform: (  # noqa: E731
        ("fake", module, module.capabilities()[platform])
        if platform in module.capabilities()
        else None
    )
    creds = Credentials(host="192.0.2.1", username="u", password="p")
    return (
        mock.patch("netbox_compare.runner.connection_for_platform", selected),
        mock.patch("netbox_compare.runner.resolve_credentials", lambda device: creds),
        mock.patch("netbox_compare.jobs.RunCommandJob.enqueue", lambda **kw: None),
    )


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vrp = Platform.objects.create(name="VRP", slug="vrp")
        cls.readonly = Platform.objects.create(name="RO", slug="readonly")
        cls.device = create_test_device("r1")
        cls.device.platform = cls.vrp
        cls.device.save()
        cls.ro_device = create_test_device("r2")
        cls.ro_device.platform = cls.readonly
        cls.ro_device.save()
        cls.open_cmd = CommandTemplate.objects.create(
            name="cpu", command="display cpu-usage", mcp_enabled=True
        )
        cls.closed_cmd = CommandTemplate.objects.create(
            name="ping",
            command="ping {target}",
            parameters=[{"name": "target"}],
            mcp_enabled=False,
        )

    def setUp(self):
        FakeSession.sent = []
        FakeSession.output = "cpu 3%"
        for p in patched():
            p.start()
            self.addCleanup(p.stop)

    def make_user(self, name, grants):
        """grants: [(model, [actions], constraints)]"""
        user = User.objects.create_user(name)
        for model, actions, constraints in grants:
            perm = ObjectPermission.objects.create(
                name=f"{name}-{model._meta.model_name}-{'-'.join(actions)}",
                actions=actions,
                constraints=constraints,
            )
            perm.object_types.add(ContentType.objects.get_for_model(model))
            perm.users.add(user)
        return user

    def client_for(self, user):
        token = Token.objects.create(user=user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {TOKEN_PREFIX}{token.key}.{token.token}")
        return client


class QueueApiTests(Base):
    url = "/api/plugins/compare/command-runs/queue/"

    def agent(self):
        from dcim.models import Device

        return self.make_user(
            "agent",
            [
                (CommandRun, ["view", "add"], None),
                (CommandTemplate, ["view"], {"mcp_enabled": True}),
                (Device, ["view"], None),
            ],
        )

    def test_agent_runs_an_mcp_enabled_command(self):
        client = self.client_for(self.agent())
        r = client.post(
            self.url, {"template": self.open_cmd.pk, "device": self.device.pk}, format="json"
        )
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data["rendered_command"], "display cpu-usage")
        self.assertEqual(r.data["requested_by_name"], "agent")
        run = CommandRun.objects.get(pk=r.data["id"])
        self.assertEqual(run.status, CommandRunStatusChoices.PENDING)

    def test_token_constraint_blocks_commands_not_enabled_for_mcp(self):
        client = self.client_for(self.agent())
        r = client.post(
            self.url,
            {
                "template": self.closed_cmd.pk,
                "device": self.device.pk,
                "arguments": {"target": "x"},
            },
            format="json",
        )
        self.assertEqual(r.status_code, 400)
        self.assertFalse(CommandRun.objects.exists())
        listed = client.get("/api/plugins/compare/commands/").data["results"]
        self.assertEqual([c["name"] for c in listed], ["cpu"])

    def test_administrator_without_constraint_runs_any_command(self):
        from dcim.models import Device

        admin = self.make_user(
            "admin",
            [
                (CommandRun, ["view", "add"], None),
                (CommandTemplate, ["view"], None),
                (Device, ["view"], None),
            ],
        )
        r = self.client_for(admin).post(
            self.url,
            {
                "template": self.closed_cmd.pk,
                "device": self.device.pk,
                "arguments": {"target": "10.0.0.1"},
            },
            format="json",
        )
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data["rendered_command"], "ping 10.0.0.1")

    def test_invalid_arguments_and_unsupported_devices_are_rejected_without_a_record(self):
        from dcim.models import Device

        admin = self.make_user(
            "admin",
            [
                (CommandRun, ["view", "add"], None),
                (CommandTemplate, ["view"], None),
                (Device, ["view"], None),
            ],
        )
        client = self.client_for(admin)
        for payload in (
            {
                "template": self.closed_cmd.pk,
                "device": self.device.pk,
                "arguments": {"target": "x; reload"},
            },
            {"template": self.closed_cmd.pk, "device": self.device.pk},
            {"template": self.open_cmd.pk, "device": self.ro_device.pk},  # no exec support
            {"template": "1", "device": self.device.pk},
        ):
            r = client.post(self.url, payload, format="json")
            self.assertEqual(r.status_code, 400, (payload, r.content))
        self.assertFalse(CommandRun.objects.exists())

    def test_without_add_permission(self):
        from dcim.models import Device

        viewer = self.make_user(
            "viewer",
            [
                (CommandRun, ["view"], None),
                (CommandTemplate, ["view"], None),
                (Device, ["view"], None),
            ],
        )
        r = self.client_for(viewer).post(
            self.url, {"template": self.open_cmd.pk, "device": self.device.pk}, format="json"
        )
        self.assertEqual(r.status_code, 403)

    def test_the_audit_log_cannot_be_edited_or_deleted_through_the_api(self):
        from dcim.models import Device

        admin = self.make_user(
            "admin",
            [
                (CommandRun, ["view", "add", "change", "delete"], None),
                (CommandTemplate, ["view"], None),
                (Device, ["view"], None),
            ],
        )
        client = self.client_for(admin)
        run = enqueue_command_run(self.open_cmd, self.device, admin, {})
        url = f"/api/plugins/compare/command-runs/{run.pk}/"
        self.assertIn(client.delete(url).status_code, (404, 405))
        self.assertIn(client.patch(url, {"output": "x"}, format="json").status_code, (404, 405))

    def test_creating_a_command_validates_the_template(self):

        admin = self.make_user("cmdadmin", [(CommandTemplate, ["view", "add"], None)])
        client = self.client_for(admin)
        base = "/api/plugins/compare/commands/"
        bad = client.post(
            base, {"name": "x", "command": "show {a}", "parameters": []}, format="json"
        )
        self.assertEqual(bad.status_code, 400)
        good = client.post(
            base,
            {"name": "x", "command": "show {a}", "parameters": [{"name": "a"}]},
            format="json",
        )
        self.assertEqual(good.status_code, 201, good.content)
        self.assertFalse(good.data["mcp_enabled"])


class RunnerTests(Base):
    def test_run_records_the_output(self):
        run = enqueue_command_run(self.closed_cmd, self.device, None, {"target": "10.0.0.1"})
        self.assertEqual(CommandRun.objects.get(pk=run.pk).status, "pending")  # audited first
        run_command(run)
        run.refresh_from_db()
        self.assertEqual(run.status, "completed")
        self.assertEqual(run.output, "cpu 3%")
        self.assertEqual(FakeSession.sent, ["ping 10.0.0.1"])
        self.assertEqual((run.connection_module, run.platform), ("fake", "vrp"))
        self.assertIsNotNone(run.completed)

    def test_failure_is_recorded(self):
        FakeSession.output = None
        run = enqueue_command_run(self.open_cmd, self.device, None, {})
        with self.assertRaises(ConnectionModuleError):
            run_command(run)
        run.refresh_from_db()
        self.assertEqual((run.status, run.error), ("failed", "boom"))

    def test_the_stored_command_is_sent_even_if_the_template_is_edited_meanwhile(self):
        run = enqueue_command_run(self.open_cmd, self.device, None, {})
        self.open_cmd.command = "reload"
        self.open_cmd.save()
        run_command(run)
        self.assertEqual(FakeSession.sent, ["display cpu-usage"])

    def test_record_survives_deleting_the_command_and_device(self):
        run = enqueue_command_run(self.open_cmd, self.device, None, {})
        self.open_cmd.delete()
        run.refresh_from_db()
        self.assertEqual((run.template_name, run.device_name), ("cpu", "r1"))
        with self.assertRaises(CommandRunError):
            run_command(run)  # the command is gone: nothing is sent
        self.assertEqual(FakeSession.sent, [])
        run.refresh_from_db()
        self.assertEqual(run.status, "failed")

    def test_platform_restriction(self):
        self.open_cmd.platforms.set([self.readonly])
        from netbox_compare.runner import CommandRunError

        with self.assertRaises(CommandRunError):
            enqueue_command_run(self.open_cmd, self.device, None, {})


class UiTests(Base):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user("root", is_superuser=True)
        self.client.force_login(self.user)

    def test_pages_render(self):
        run = enqueue_command_run(self.closed_cmd, self.device, self.user, {"target": "h"})
        run_command(run)
        for name, args in (
            ("commandtemplate_list", []),
            ("commandtemplate_add", []),
            ("commandtemplate", [self.closed_cmd.pk]),
            ("commandtemplate_edit", [self.closed_cmd.pk]),
            ("commandtemplate_run", [self.closed_cmd.pk]),
            ("commandrun_list", []),
            ("commandrun", [run.pk]),
        ):
            r = self.client.get(reverse(f"plugins:netbox_compare:{name}", args=args))
            self.assertEqual(r.status_code, 200, name)

    def test_run_form_queues_a_run(self):
        r = self.client.post(
            reverse("plugins:netbox_compare:commandtemplate_run", args=[self.closed_cmd.pk]),
            {"device": self.device.pk, "arg__target": "10.1.1.1"},
        )
        self.assertEqual(r.status_code, 302, getattr(r, "content", b"")[:500])
        run = CommandRun.objects.get()
        self.assertEqual((run.rendered_command, run.requested_by_name), ("ping 10.1.1.1", "root"))

    def test_run_form_shows_validation_errors(self):
        r = self.client.post(
            reverse("plugins:netbox_compare:commandtemplate_run", args=[self.closed_cmd.pk]),
            {"device": self.device.pk, "arg__target": "a b"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertFalse(CommandRun.objects.exists())

    def test_no_edit_or_delete_pages_for_the_audit_log(self):
        run = enqueue_command_run(self.open_cmd, self.device, self.user, {})
        for suffix in ("edit", "delete"):
            with self.assertRaises(NoReverseMatch):
                reverse(f"plugins:netbox_compare:commandrun_{suffix}", args=[run.pk])


class ComparisonQueueApiTests(Base):
    """POST comparisons/queue/ (the MCP adapter's request_comparison)."""

    url = "/api/plugins/compare/comparisons/queue/"

    def setUp(self):
        super().setUp()
        from netbox_compare.models import ComparisonPolicy

        self.policy = ComparisonPolicy.objects.create(
            name="p", is_default=True, fields={"device.model": {"enabled": True, "severity": "low"}}
        )
        stack = mock.patch("netbox_compare.jobs.CompareDeviceJob.enqueue", lambda **kw: None)
        stack.start()
        self.addCleanup(stack.stop)
        # The API view imports connection_for_platform under its own name.
        module = FakeModule({})
        view = mock.patch(
            "netbox_compare.api.views.connection_for_platform",
            lambda platform: (
                ("fake", module, module.capabilities()[platform])
                if platform in module.capabilities()
                else None
            ),
        )
        view.start()
        self.addCleanup(view.stop)

    def user(self, *extra):
        from dcim.models import Device

        from netbox_compare.models import Comparison

        return self.make_user(
            "cmp",
            [
                (Comparison, ["view", "add"], None),
                (ComparisonPolicy_(), ["view"], None),
                (Device, ["view"], None),
                *extra,
            ],
        )

    def test_queues_with_the_default_policy(self):
        r = self.client_for(self.user()).post(self.url, {"device": self.device.pk}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data["policy"]["id"], self.policy.pk)

    def test_rejects_devices_without_a_connection_module_and_missing_permission(self):
        client = self.client_for(self.user())
        no_platform = create_test_device("noplat")
        self.assertEqual(
            client.post(self.url, {"device": no_platform.pk}, format="json").status_code, 400
        )
        viewer = self.make_user("v", [])
        self.assertEqual(
            self.client_for(viewer)
            .post(self.url, {"device": self.device.pk}, format="json")
            .status_code,
            403,
        )


def ComparisonPolicy_():
    from netbox_compare.models import ComparisonPolicy

    return ComparisonPolicy
