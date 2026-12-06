"""Three typed, read-only offline tools using the project's real MCP SDK."""
from typing import Annotated, Literal, Any

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field, StrictBool

import demo_backend as backend

mcp = MCPServer("Offline portfolio demonstration")
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                       idempotent_hint=True, open_world_hint=False)


@mcp.tool(annotations=READ, structured_output=True)
def get_operations_health(
    service_ids: Annotated[list[Literal["collector", "market-export"]], Field(min_length=1, max_length=2)] = ["collector", "market-export"],
) -> dict[str, Any]:
    """Read synthetic service and cache health; no production connection is made."""
    return backend.get_operations_health(service_ids)


@mcp.tool(annotations=READ, structured_output=True)
def get_collector_statistics(
    period: Literal["2026-09", "2026-10"],
    world: Literal["all"] = "all",
    sections: Annotated[list[Literal["runs", "attempts"]], Field(min_length=1, max_length=2)] = ["runs", "attempts"],
) -> dict[str, Any]:
    """Read synthetic UTC monthly counters, distinguishing logical cycles and retries."""
    return backend.get_collector_statistics(period, world, sections)


@mcp.tool(annotations=READ, structured_output=True)
def plan_demo_upgrade(
    demo_case: Literal["value", "overflow"],
    budget_C: Annotated[int, Field(strict=True, ge=0, le=backend.MAX_BUDGET_C)],
    owns_donor: StrictBool = False,
) -> dict[str, Any]:
    """Calculate an offline upgrade route using synthetic inputs and the real deterministic core."""
    return backend.plan_demo_upgrade(demo_case, budget_C, owns_donor)


if __name__ == "__main__":
    mcp.run(transport="stdio")
