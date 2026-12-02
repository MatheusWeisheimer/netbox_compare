"""Client for the plugin's REST API: the only thing the adapter talks to.

The adapter never touches the database or the devices. It exposes a fixed, small set of
operations (see :mod:`netbox_compare_mcp.server`); creating or editing command templates and
applying fixes have no method here, so they cannot be reached even by mistake. The API token's own
permissions are the second barrier: give it only the permissions listed in the README.
"""

from __future__ import annotations

import os
from typing import Any

import requests

API_ROOT = "/api/plugins/compare/"
DEFAULT_TIMEOUT = 20.0


class NetBoxError(Exception):
    """A request to NetBox failed. The message is safe to show to the agent."""


class CompareClient:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        verify: bool | str = True,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.base = url.rstrip("/") + API_ROOT
        self.verify = verify
        self.timeout = timeout
        self.session = requests.Session()
        # NetBox 4.5 tokens: v2 ("nbt_<key>.<secret>") use Bearer, v1 (40 hex) use Token.
        scheme = "Bearer" if token.startswith("nbt_") else "Token"
        self.session.headers.update(
            {"Authorization": f"{scheme} {token}", "Accept": "application/json"}
        )

    @classmethod
    def from_env(cls) -> CompareClient:
        url = os.environ.get("NBC_MCP_NETBOX_URL", "").strip()
        token = os.environ.get("NBC_MCP_NETBOX_TOKEN", "").strip()
        if not url or not token:
            raise SystemExit("Set NBC_MCP_NETBOX_URL and NBC_MCP_NETBOX_TOKEN.")
        # An empty NBC_MCP_VERIFY must not disable verification: only "false" does.
        verify: bool | str = os.environ.get("NBC_MCP_VERIFY", "").strip() or True
        if isinstance(verify, str) and verify.lower() == "false":
            verify = False
        return cls(url, token, verify=verify)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self.session.request(
                method, self.base + path, timeout=self.timeout, verify=self.verify, **kwargs
            )
        except requests.RequestException as exc:
            raise NetBoxError(f"Could not reach NetBox: {type(exc).__name__}") from exc
        if response.status_code in (401, 403):
            raise NetBoxError("NetBox refused the request: the API token lacks permission.")
        if response.status_code == 404:
            raise NetBoxError("Not found.")
        if response.status_code == 400:
            raise NetBoxError(f"Invalid request: {_detail(response)}")
        if not response.ok:
            raise NetBoxError(f"NetBox returned HTTP {response.status_code}.")
        return response.json()

    def comparisons(
        self,
        *,
        device_id: int | None = None,
        status: str | None = None,
        run_id: int | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "ordering": "-id", "brief": "true"}
        if device_id is not None:
            params["device_id"] = device_id
        if status:
            params["status"] = status
        if run_id is not None:
            params["run_id"] = run_id
        return self._request("GET", "comparisons/", params=params)

    def comparison(self, comparison_id: int) -> dict[str, Any]:
        return self._request("GET", f"comparisons/{comparison_id}/")

    def runs(self, *, limit: int = 20) -> dict[str, Any]:
        return self._request(
            "GET", "runs/", params={"limit": limit, "ordering": "-id", "brief": "true"}
        )

    def run(self, run_id: int) -> dict[str, Any]:
        return self._request("GET", f"runs/{run_id}/")

    def policies(self) -> dict[str, Any]:
        return self._request("GET", "policies/", params={"limit": 100})

    def command_templates(self, *, limit: int = 100) -> dict[str, Any]:
        # The token's permission is the real barrier; asking only for MCP-enabled commands keeps
        # the adapter correct even with a broader token.
        return self._request(
            "GET", "commands/", params={"mcp_enabled": "true", "limit": limit, "ordering": "name"}
        )

    def command_run(self, run_id: int) -> dict[str, Any]:
        return self._request("GET", f"command-runs/{run_id}/")

    def queue_command_run(
        self, template_id: int, device_id: int, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        body = {"template": template_id, "device": device_id, "arguments": arguments}
        return self._request("POST", "command-runs/queue/", json=body)

    def queue_comparison(self, device_id: int, policy_id: int | None) -> dict[str, Any]:
        body: dict[str, Any] = {"device": device_id}
        if policy_id is not None:
            body["policy"] = policy_id
        return self._request("POST", "comparisons/queue/", json=body)


def _detail(response: requests.Response) -> str:
    try:
        return str(response.json())[:500]
    except ValueError:
        return "(no detail)"
