"""MCP server (stdio) exposing netbox-compare to agents.

Exposed (spec): query comparisons and divergences, request new comparisons, run command
templates that an administrator declared *and* enabled for MCP.
Never exposed: creating or editing command templates, applying fixes.
"""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from netbox_compare_mcp.client import CompareClient

SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}

INSTRUCTIONS = (
    "Query configuration drift between NetBox documentation and live network devices, and "
    "request new comparisons. A comparison runs in the background: after request_comparison, "
    "poll get_comparison until its status is 'completed' or 'failed'. Command templates work "
    "the same way: run_command_template, then poll get_command_run for the output. Every run "
    "is audit-logged in NetBox. This server cannot apply "
    "fixes or change anything in NetBox or on devices; the administrator does that in NetBox."
)


def _slim_comparison(data: dict[str, Any], *, with_divergences: bool = True) -> dict[str, Any]:
    out = {
        k: data.get(k)
        for k in (
            "id",
            "status",
            "started",
            "completed",
            "platform",
            "match_count",
            "divergence_count",
            "not_comparable",
            "error",
        )
    }
    out["status"] = _value(out["status"])
    device = data.get("device") or {}
    policy = data.get("policy") or {}
    out["device"] = {"id": device.get("id"), "name": device.get("name")}
    out["policy"] = {"id": policy.get("id"), "name": policy.get("name")}
    if with_divergences:
        out["divergences"] = [
            {
                k: d.get(k)
                for k in (
                    "object_type",
                    "object_key",
                    "kind",
                    "field",
                    "severity",
                    "documented",
                    "observed",
                )
            }
            for d in data.get("divergences", [])
        ]
    return out


def build_server(client: CompareClient | None = None) -> MCPServer:
    mcp = MCPServer("netbox-compare", instructions=INSTRUCTIONS)
    api = client or CompareClient.from_env()

    def c() -> CompareClient:
        return api

    @mcp.tool()
    def list_comparisons(
        device_id: int | None = None,
        status: str | None = None,
        run_id: int | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """List comparisons, newest first (summary only, no divergences).

        status: pending, running, completed or failed. Use get_comparison for the divergences.
        """
        data = c().comparisons(
            device_id=device_id, status=status, run_id=run_id, limit=min(max(limit, 1), 100)
        )
        return {
            "count": data["count"],
            "results": [
                {
                    "id": r["id"],
                    "device": (r.get("device") or {}).get("name"),
                    "device_id": (r.get("device") or {}).get("id"),
                    "policy": (r.get("policy") or {}).get("name"),
                    "status": (r.get("status") or {}).get("value", r.get("status")),
                    "divergence_count": r.get("divergence_count"),
                }
                for r in data["results"]
            ],
        }

    @mcp.tool()
    def get_comparison(comparison_id: int) -> dict[str, Any]:
        """One comparison with every divergence (documented vs observed value, severity).

        not_comparable lists fields that could not be checked (neither match nor divergence).
        """
        return _slim_comparison(c().comparison(comparison_id))

    @mcp.tool()
    def device_divergences(device_id: int, min_severity: str = "low") -> dict[str, Any]:
        """Divergences from the latest completed comparison of a device.

        min_severity: low, medium, high or critical. Says so if the device was never compared.
        """
        if min_severity not in SEVERITY_ORDER:
            raise ValueError(f"min_severity must be one of {sorted(SEVERITY_ORDER)}")
        found = c().comparisons(device_id=device_id, status="completed", limit=1)["results"]
        if not found:
            return {"comparison": None, "note": "No completed comparison for this device."}
        data = _slim_comparison(c().comparison(found[0]["id"]))
        floor = SEVERITY_ORDER[min_severity]
        data["divergences"] = [
            d for d in data["divergences"] if SEVERITY_ORDER.get(_value(d["severity"]), 0) >= floor
        ]
        return data

    @mcp.tool()
    def list_runs(limit: int = 20) -> dict[str, Any]:
        """List scheduled-job results (runs), newest first."""
        data = c().runs(limit=min(max(limit, 1), 100))
        return {
            "count": data["count"],
            "results": [
                {"id": r["id"], "name": r.get("name"), "status": _value(r.get("status"))}
                for r in data["results"]
            ],
        }

    @mcp.tool()
    def get_run(run_id: int) -> dict[str, Any]:
        """A scheduled-job result: its comparisons (with divergences), skipped devices and
        notification deliveries."""
        data = c().run(run_id)
        return {
            "id": data["id"],
            "name": data.get("name"),
            "status": _value(data.get("status")),
            "skipped": data.get("skipped"),
            "finalized": data.get("finalized"),
            "comparisons": [_slim_comparison(x) for x in data.get("comparisons", [])],
            "deliveries": data.get("deliveries", []),
        }

    @mcp.tool()
    def list_policies() -> list[dict[str, Any]]:
        """Comparison policies (which fields are compared and their severity). Needed to pick
        a policy_id for request_comparison."""
        return [
            {
                "id": p["id"],
                "name": p["name"],
                "is_default": p["is_default"],
                "enabled_fields": sorted(
                    f for f, v in (p.get("fields") or {}).items() if v.get("enabled")
                ),
            }
            for p in c().policies()["results"]
        ]

    @mcp.tool()
    def request_comparison(device_id: int, policy_id: int | None = None) -> dict[str, Any]:
        """Queue a comparison of one device. Uses the default policy unless policy_id is given.

        Returns the queued comparison; poll get_comparison with its id. Detect-and-report
        only: nothing is changed in NetBox or on the device.
        """
        data = c().queue_comparison(device_id, policy_id)
        return _slim_comparison(data, with_divergences=False)

    @mcp.tool()
    def list_command_templates() -> list[dict[str, Any]]:
        """Command templates you may run: id, description, the command template and its parameters.

        Only commands an administrator enabled for MCP are listed. A parameter value must match
        its 'choices' or 'pattern' (default: letters, digits and _ . : / @ -).
        """
        return [
            {
                "id": c["id"],
                "name": c["name"],
                "description": c.get("description", ""),
                "command": c["command"],
                "parameters": c.get("parameters", []),
                "platforms": [p.get("slug") or p.get("name") for p in c.get("platforms", [])],
            }
            for c in c().command_templates()["results"]
        ]

    @mcp.tool()
    def run_command_template(
        template_id: int, device_id: int, arguments: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Queue a command template on one device and return the run (poll get_command_run).

        arguments: {parameter name: value} for the command's parameters. The command may change
        things on the device if the administrator wrote it that way: run only what the user
        asked for. The run is recorded in NetBox with the command, device, output and time.
        """
        return _slim_run(c().queue_command_run(template_id, device_id, arguments or {}))

    @mcp.tool()
    def get_command_run(run_id: int) -> dict[str, Any]:
        """A command run: status (pending, running, completed, failed), output and error."""
        return _slim_run(c().command_run(run_id))

    return mcp


def _slim_run(data: dict[str, Any]) -> dict[str, Any]:
    out = {
        k: data.get(k)
        for k in (
            "id",
            "template_name",
            "device_name",
            "rendered_command",
            "started",
            "completed",
            "output",
            "error",
        )
    }
    out["status"] = _value(data.get("status"))
    return out


def _value(choice: Any) -> Any:
    """NetBox serializes choice fields as {"value", "label"}; plain strings pass through."""
    return choice.get("value") if isinstance(choice, dict) else choice


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
