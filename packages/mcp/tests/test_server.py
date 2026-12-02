import asyncio

import pytest

from netbox_compare_mcp.client import CompareClient, NetBoxError
from netbox_compare_mcp.server import build_server

ALLOWED = {
    "list_comparisons",
    "get_comparison",
    "device_divergences",
    "list_runs",
    "get_run",
    "list_policies",
    "request_comparison",
    "list_command_templates",
    "run_command_template",
    "get_command_run",
}

COMPARISON = {
    "id": 7,
    "status": {"value": "completed", "label": "Completed"},
    "device": {"id": 3, "name": "r1", "url": "x"},
    "policy": {"id": 1, "name": "Default"},
    "match_count": 4,
    "divergence_count": 2,
    "not_comparable": [],
    "divergences": [
        {
            "object_type": "interface",
            "object_key": "Eth1",
            "kind": "field",
            "field": "mtu",
            "severity": "low",
            "documented": "1500",
            "observed": "9000",
            "resolution": "",
            "resolved_by": None,
        },
        {
            "object_type": "device",
            "object_key": "r1",
            "kind": "field",
            "field": "serial_number",
            "severity": "high",
            "documented": "A",
            "observed": "B",
            "resolution": "",
        },
    ],
}


class FakeClient:
    def __init__(self):
        self.queued = []

    def comparisons(self, **kw):
        self.last = kw
        return {"count": 1, "results": [COMPARISON]}

    def comparison(self, comparison_id):
        return COMPARISON

    def command_templates(self):
        return {
            "results": [
                {
                    "id": 1,
                    "name": "cpu",
                    "command": "display cpu-usage",
                    "parameters": [],
                    "platforms": [{"slug": "vrp", "name": "VRP"}],
                }
            ]
        }

    def queue_command_run(self, template_id, device_id, arguments):
        self.ran = (template_id, device_id, arguments)
        return {
            "id": 9,
            "status": {"value": "pending", "label": "Pending"},
            "rendered_command": "display cpu-usage",
            "output": "",
            "template_name": "cpu",
        }

    def command_run(self, run_id):
        return {"id": run_id, "status": "completed", "output": "cpu 3%", "extra": "dropped"}

    def queue_comparison(self, device_id, policy_id):
        self.queued.append((device_id, policy_id))
        return {**COMPARISON, "status": {"value": "pending"}, "divergences": []}


def call(server, name, args):
    return None, asyncio.run(server.call_tool(name, args)).structured_content


def test_only_the_allowed_tools_are_exposed():
    names = {t.name for t in asyncio.run(build_server(FakeClient()).list_tools())}
    assert names == ALLOWED


def test_device_divergences_filters_by_severity_and_hides_resolution_fields():
    _, structured = call(
        build_server(FakeClient()), "device_divergences", {"device_id": 3, "min_severity": "high"}
    )
    assert [d["field"] for d in structured["divergences"]] == ["serial_number"]
    assert "resolution" not in structured["divergences"][0]
    assert structured["status"] == "completed"


def test_request_comparison_passes_ids_and_omits_divergences():
    fake = FakeClient()
    _, structured = call(build_server(fake), "request_comparison", {"device_id": 3})
    assert fake.queued == [(3, None)]
    assert "divergences" not in structured and structured["status"] == "pending"


def test_client_auth_scheme_depends_on_token_version():
    assert (
        CompareClient("http://nb", "nbt_k.s").session.headers["Authorization"].startswith("Bearer ")
    )
    assert CompareClient("http://nb", "abc123").session.headers["Authorization"] == "Token abc123"


def test_client_maps_permission_errors(monkeypatch):
    client = CompareClient("http://nb", "t")

    class R:
        status_code = 403
        ok = False

    monkeypatch.setattr(client.session, "request", lambda *a, **k: R())
    with pytest.raises(NetBoxError, match="lacks permission"):
        client.policies()


def test_command_template_tools():
    fake = FakeClient()
    server = build_server(fake)
    _, listed = call(server, "list_command_templates", {})
    assert listed["result"][0]["platforms"] == ["vrp"]
    _, run = call(server, "run_command_template", {"template_id": 1, "device_id": 3})
    assert fake.ran == (1, 3, {}) and run["status"] == "pending"
    _, polled = call(server, "get_command_run", {"run_id": 9})
    assert polled["output"] == "cpu 3%" and "extra" not in polled


def test_client_only_asks_for_mcp_enabled_commands(monkeypatch):
    client = CompareClient("http://nb", "t")
    seen = {}

    def fake(method, path, **kw):
        seen.update(path=path, **kw)
        return {"results": []}

    monkeypatch.setattr(client, "_request", fake)
    client.command_templates()
    assert seen["params"]["mcp_enabled"] == "true"
