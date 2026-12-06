"""Build public, synthetic static fixtures from exactly the local MCP handlers."""
from pathlib import Path
import json

from demo_backend import DISCLOSURE, call_demo_tool


def fixture_calls():
    calls = [{"name": "get_operations_health", "arguments": {"service_ids": ["collector", "market-export"]}}]
    for period in ("2026-09", "2026-10"):
        calls.append({"name": "get_collector_statistics", "arguments": {
            "period": period, "world": "all", "sections": ["runs", "attempts"]}})
    for case, budgets in (("value", (150000,190000,250000)), ("overflow", (2500000,3100000,3600000))):
        for budget in budgets:
            for owned in (False, True):
                calls.append({"name": "plan_demo_upgrade", "arguments": {
                    "demo_case": case, "budget_C": budget, "owns_donor": owned}})
    return calls


def build():
    calls = fixture_calls()
    for call in calls:
        call["data"] = call_demo_tool(call["name"], call["arguments"])
    return {"version": 1, "disclosure": DISCLOSURE, "calls": calls}


if __name__ == "__main__":
    path = Path(__file__).resolve().parent / "dist" / "demo-fixtures.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = build()
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Built {len(payload['calls'])} synthetic tool-call fixtures.")
