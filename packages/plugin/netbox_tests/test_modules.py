"""Integration tests for module priority and the modules page, against a real NetBox.

Run as described in ``test_command_templates``.
"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from netbox_compare import modules
from netbox_compare_core import ConnectionModule, PlatformCapabilities, entrypoints

User = get_user_model()


class FakeModule(ConnectionModule):
    def capabilities(self):
        return {"vrp": PlatformCapabilities(readable=frozenset(), exec_commands=True)}

    def public_settings(self):
        return {"url": self.config["url"]}

    def open(self, platform, credentials):
        raise NotImplementedError


def fake(name):
    instance = FakeModule({"url": f"https://{name}.example", "password": "hunter2"})
    return modules.ConfiguredModule(name, instance)


class ModulePriorityTest(TestCase):
    def setUp(self):
        loaded = {
            entrypoints.CONNECTIONS: [
                fake("first"),
                fake("second"),
                modules.ConfiguredModule("broken", error="ValueError: bad"),
            ],
            entrypoints.CREDENTIALS: [],
            entrypoints.NOTIFICATIONS: [],
        }
        patcher = mock.patch.dict(modules._loaded, loaded)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.url = reverse("plugins:netbox_compare:module_list")
        self.move_url = reverse("plugins:netbox_compare:module_move")

    def picked(self):
        return modules.connection_for_platform("vrp")[0]

    def test_saved_order_decides_which_module_is_picked(self):
        self.assertEqual(self.picked(), "first")
        modules.move_module("connections", "second", up=True)
        self.assertEqual(self.picked(), "second")
        self.assertEqual(
            [m.name for m in modules.configured_modules("connections")],
            ["second", "first", "broken"],
        )

    def test_superuser_sees_page_and_moves_modules(self):
        self.client.force_login(User.objects.create_user("root", is_superuser=True))
        response = self.client.get(self.url)
        self.assertContains(response, "https://first.example")
        self.assertContains(response, "ValueError: bad")
        self.assertNotContains(response, "hunter2")

        data = {"kind": "connections", "name": "second", "direction": "up"}
        self.assertRedirects(self.client.post(self.move_url, data), self.url)
        self.assertEqual(self.picked(), "second")

    def test_other_users_are_refused(self):
        self.client.force_login(User.objects.create_user("someone"))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        data = {"kind": "connections", "name": "second", "direction": "up"}
        self.assertEqual(self.client.post(self.move_url, data).status_code, 403)
        self.assertEqual(self.picked(), "first")
