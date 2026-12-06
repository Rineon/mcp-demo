"""Read-only synthetic data and real, offline deterministic calculations.

No credentials, production data, database, network, or model API is loaded.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "engine"))
from fusion_demo_engine.planner import plan as calculate_plan


DISCLOSURE = (
    "Synthetic portfolio demonstration. Equipment IDs, acquisition prices, inventory, "
    "service states and statistics are demo inputs, not live production output or market quotes. "
    "Fusion results are calculated by the vendored deterministic project core. "
    "Explanations are prewritten; no model API, purchases, bids or game actions are performed."
)
MAX_BUDGET_C = 10_000_000
SERVICE_IDS = ("collector", "market-export")
AS_OF = "2026-11-08T12:00:00Z"


def _equipment(equipment_id, stats, *, template="demo-robe", slot="body", **extra):
    return {"id": equipment_id, "world": "persistent", "template": template,
            "slot": slot, "quality": "legendary", "upgrade_level": 0,
            "stats": dict(stats), **extra}


def get_operations_health(service_ids=None):
    if service_ids is None:
        service_ids = list(SERVICE_IDS)
    if (type(service_ids) is not list or not 1 <= len(service_ids) <= 2
            or any(type(item) is not str or item not in SERVICE_IDS for item in service_ids)
            or len(set(service_ids)) != len(service_ids)):
        raise ValueError("Choose one or two distinct demo service IDs.")
    services = []
    for service_id in service_ids:
        market = service_id == "market-export"
        service = {
            "service_id": service_id,
            "states": [{"unit": "demo-" + service_id + ".service", "properties": {
                "LoadState": "loaded", "ActiveState": "inactive", "SubState": "dead",
                "Result": "success", "ExecMainStatus": "0", "Type": "oneshot",
                "ExecMainStartTimestamp": "2026-11-08T11:59:00Z" if market else "2026-11-08T09:00:00Z",
                "ExecMainExitTimestamp": "2026-11-08T11:59:02Z" if market else "2026-11-08T09:03:00Z"
            }, "interpretation": "oneshot_idle_can_be_normal"}],
            "timers": [{"unit": "demo-" + service_id + ".timer", "properties": {
                "LoadState": "loaded", "ActiveState": "active",
                "LastTriggerUSec": "2026-11-08T11:59:00Z" if market else "2026-11-08T09:00:00Z",
                "NextElapseUSecRealtime": "2026-11-08T12:09:00Z" if market else "2026-11-09T09:00:00Z"
            }}],
            "caches": [], "instance_coverage": "fixed_unit",
            "business_completion": "not_inferred_from_exit_status"
        }
        if market:
            service["caches"] = [{
                "kind": "market_manifest", "artifact": "synthetic-market-manifest.json",
                "status": "warning", "freshness": "fresh",
                "status_reason": "source_observation_stale",
                "generated_at": "2026-11-08T11:59:00Z", "export_age_seconds": 60,
                "freshness_threshold_seconds": 2700, "content_validation": "full_json_syntax",
                "scopes": [{"world": "persistent", "series": "demo", "current": True,
                    "market_observed_at": "2026-11-06T09:00:00Z", "source_freshness": "stale",
                    "source_status_reason": "source_observation_stale", "source_age_seconds": 183600,
                    "items": 120}],
                "definitions": "Manifest export freshness and source market observation freshness are independent."
            }]
        services.append(service)
    return {"status": "ok", "as_of": AS_OF, "timezone": "UTC", "services": services,
            "cache_policy": "fixed_paths_bounded_metadata_export_and_source_times_separate",
            "data_source": "synthetic_demo", "disclosure": DISCLOSURE}


def get_collector_statistics(period, world="all", sections=None):
    if period not in ("2026-09", "2026-10") or type(period) is not str:
        raise ValueError("This demo has synthetic data for 2026-09 and 2026-10 only.")
    if world != "all":
        raise ValueError("The demo supports the shared all-world collection scope only.")
    if sections is None:
        sections = ["runs", "attempts"]
    if (type(sections) is not list or not 1 <= len(sections) <= 2
            or any(type(s) is not str or s not in ("runs", "attempts") for s in sections)
            or len(set(sections)) != len(sections)):
        raise ValueError("Choose runs, attempts, or both, without duplicates.")
    count = 10 if period == "2026-09" else 12
    retry = 0 if period == "2026-09" else 1
    def run_counts(total):
        return dict(total=total, complete=total, failed=0, running=0, interrupted=0, unknown=0, legacy=0)
    def metrics(cycles, retries):
        return {"attempts": {"native_scope": "all_world_collection_cycles",
                "known_cycles": cycles, "attempt_count": cycles + retries, "complete": cycles,
                "failed": 0, "running": 0, "interrupted": 0, "retry_pending": 0, "unknown": 0,
                "recovered_after_retry": retries, "incomplete_attempt_history": 0},
            "runs": {"live": run_counts(cycles * 2), "imports": run_counts(0),
                "worlds": {w: {"live": run_counts(cycles), "imports": run_counts(0)}
                           for w in ("persistent", "isekai")}}}
    select = lambda m: {key: m[key] for key in sections}
    end = "2026-10-01T00:00:00Z" if period == "2026-09" else "2026-11-01T00:00:00Z"
    buckets = []
    days = 30 if period == "2026-09" else 31
    for day in range(1, days + 1):
        has_run = day <= count
        buckets.append({"period": f"{period}-{day:02}",
                        "coverage": "observed_records" if has_run else "no_records",
                        "metrics": select(metrics(int(has_run), int(retry and day == 5)))})
    return {"status": "ok", "dataset": "collector", "period": period, "world": world,
            "timezone": "UTC", "window_start": period + "-01T00:00:00Z", "window_end": end,
            "as_of": AS_OF, "partial_period": False,
            "coverage": {"status": "observed_records_only", "first_observed_at": "2026-09-01T09:00:00Z",
                "last_observed_at": "2026-10-12T09:03:00Z", "attempts_first_at": "2026-09-01T09:00:00Z",
                "source_completeness": "not_proven", "retention": "unknown",
                "missing_records_are_not_assumed_success": True},
            "definitions": {
                "attribution": "Cycles and linked runs belong to the first recorded attempt; retries retain that period.",
                "attempt_scope": "Attempts cover the shared all-world cycle; two world runs can belong to one cycle.",
                "cycle_outcomes": "Final outcomes count unique cycles; attempt_count includes retries. Do not subtract complete from attempt_count to infer unclassified attempts.",
                "native_units": {"attempts.known_cycles": "unique_collection_cycles",
                    "attempts.attempt_count": "raw_attempt_records_including_retries"},
                "completion": "Collection completion does not establish analysis or forum publication success.",
                "coverage": "This intentionally sparse fixture is not a monthly coverage or daily reliability claim."
            }, "totals": select(metrics(count, retry)), "buckets": buckets,
            "data_source": "synthetic_demo", "disclosure": DISCLOSURE}


def _value_request():
    return {
        "target": _equipment("demo-target", {"a": 198, "b": 197}),
        "donors": [
            _equipment("demo-strong", {"a": 199, "b": 198}, price_C=100000, price_basis="user_supplied"),
            _equipment("demo-cheap-1", {"a": 197, "b": 196}, price_C=20000, price_basis="user_supplied"),
            _equipment("demo-cheap-2", {"a": 197, "b": 196}, price_C=20000, price_basis="user_supplied")],
        "recipe": {"bindings": {"a": "demo-binding", "b": "demo-binding"}, "core_id": "60422",
                   "cores_per_charged_stat": 1, "fixed_fee_C": 0},
        "inventory": {"60422": 10}, "quotes": {"demo-binding": [[4000, 100]]},
        "goals": {"a": 200, "b": 199}}


def _overflow_request():
    names = ("Attack Damage", "Attack Accuracy", "Attack Crit Damage", "Physical Mitigation",
             "Magical Mitigation", "Crushing Mitigation", "Slashing Mitigation", "Piercing Mitigation",
             "Strength", "Dexterity", "Endurance")
    return {
        "target": _equipment("demo-power-target", dict(zip(names, (200,199,200,200,198,200,200,198,196,198,198))),
                             template="power", slot="armor"),
        "donors": [_equipment("demo-ruby", dict(zip(names, (199,183,177,176,173,192,191,199,191,200,177))),
                              template="power", slot="armor", price_C=100000, price_basis="user_supplied")],
        "inventory": {"60202": 10, "60236": 10, "60223": 10, "60230": 10,
                      "60231": 10, "60233": 10, "60422": 30},
        "quotes": {}, "goals": dict.fromkeys(names, 200)}


def plan_demo_upgrade(demo_case, budget_C, owns_donor=False):
    if type(demo_case) is not str or demo_case not in ("value", "overflow"):
        raise ValueError("Choose the value or overflow demo.")
    if type(budget_C) is not int or not 0 <= budget_C <= MAX_BUDGET_C:
        raise ValueError("Budget must be an integer from 0 to 10,000,000 C.")
    if type(owns_donor) is not bool:
        raise ValueError("owns_donor must be a boolean.")
    request = _value_request() if demo_case == "value" else _overflow_request()
    if owns_donor:
        request["donors"][0].update(price_C=0, price_basis="owned")
    request["budget_C"] = budget_C
    result = calculate_plan(**deepcopy(request))
    groups = ([("One stronger donor", ["demo-strong"]),
               ("Two cheaper donors", ["demo-cheap-1", "demo-cheap-2"])]
              if demo_case == "value" else [("One Power Armor donor", ["demo-ruby"])])
    routes = []
    for label, donor_ids in groups:
        route_request = deepcopy(request)
        route_request.pop("budget_C")
        route_request["donors"] = [d for d in route_request["donors"] if d["id"] in donor_ids]
        routes.append({"label": label, "donor_ids": donor_ids, "request": route_request,
                       "plan": calculate_plan(**deepcopy(route_request)), "budget_applied": False,
                       "disclosure": "Conditional comparison without a budget limit; all prices and inventory are demo inputs."})
    return {"demo_case": demo_case, "budget_C": budget_C, "owns_donor": owns_donor,
            "target": deepcopy(request["target"]), "donors": deepcopy(request["donors"]),
            "request": request, "plan": result, "comparison_routes": routes,
            "data_source": "synthetic_demo", "disclosure": DISCLOSURE,
            "scenario_notes": ("Simplified two-stat template with an explicit zero-fee assumption; not a real equipment fee profile."
                if demo_case == "value" else
                "Saved-preview-based Power Armor rolls and observed fee rules, with synthetic IDs, assumed donor price and demo inventory."
                )}


TOOLS = {"get_operations_health": get_operations_health,
         "get_collector_statistics": get_collector_statistics,
         "plan_demo_upgrade": plan_demo_upgrade}


def call_demo_tool(name, arguments):
    if type(name) is not str or name not in TOOLS or type(arguments) is not dict:
        raise ValueError("Unknown demo tool or invalid arguments.")
    try:
        return TOOLS[name](**arguments)
    except TypeError:
        raise ValueError("Invalid demo tool arguments.") from None
