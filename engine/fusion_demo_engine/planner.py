"""Exact best-first branch-and-bound over supplied donors and prices; never interacts with the game.

Route costs come only from the unchanged model functions: core.step,
rules.resolve_recipe, pricing.material_requirements and
pricing.price_requirements. Every returned route is replayed through them.
Only the search differs from the earlier bounded depth-first search
(docs/research/20261106-stat-fusion-review/CLAUDE_INDEPENDENT_REVIEW.md
sections 5.3-5.5):

* An admissible lower bound on the known cost of any completion. It adds
  the fusions still needed on an optimistic-donor trajectory, their fees on
  the weakest-donor trajectory, the cheapest unused donors, and the Bindings
  and Cores those fusions must use, priced on the frozen book.
* Pruning against the incumbent (with the cash, steps, donor-ID tie rule),
  against the budget, and when more fusions are needed than donors remain.
* A dominance table keyed by (ordered rolls, used donors).
* Children are visited in increasing lower bound.

Unknown fees, prices and quotes count as zero in every bound, exactly as in
known_cash_lower_bound_C. A truncated minimum-cash search also reports
proven_lower_bound_C.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from operator import attrgetter
from time import monotonic

from .core import OVERFLOW_POLICY, STAT_CAP, step
from .pricing import BINDINGS_PER_UPGRADED_STAT, MaterialBook, material_requirements, price_requirements
from .rules import resolve_recipe

CORE_CASH = {key: 20_000 for key in ("60402", "60412", "60422")}
OBJECTIVES = {"min_cash_to_targets", "max_gain_under_budget"}
PRICE_BASES = {"user_supplied", "owned", "fixed_offer", "auction_bid_cap", "historical_estimate", "historical_completed_sale", "historical_unsold_assumption"}
# The search bounds rely on this declared fee model: rounded mean of the full roll vector times a rate.
_MEAN_FEE_MODEL = "half_up_mean_times_template_rate"
_UNREACHABLE = 1 << 30


def preview_key(stats: dict[str, int], donor_id: str) -> str:
    """Canonical key for a supplied fee for this target state and donor."""
    return json.dumps([donor_id, stats], sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _nonnegative(value, name, maximum=10**15):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be a nonnegative integer within its limit")
    return value


def _synthetic_step(vector: tuple, plus_two: int) -> tuple:
    """Return core.step's final rolls for a synthetic Legendary donor.

    The donor gives a nominal +2 to the stats in bit mask ``plus_two`` and +1
    to every other uncapped stat. Capped stats feed the same overflow
    allocation as in core.step. Only the search bounds use this function, for
    the optimistic and weakest donors; tests compare it with core.step.
    """
    post = []
    overflow = 0
    for index, value in enumerate(vector):
        if value >= STAT_CAP:
            overflow += 1
            post.append(STAT_CAP)
        elif plus_two >> index & 1:
            post.append(min(STAT_CAP, value + 2))
        else:
            post.append(value + 1)
    if overflow:
        recipients = sorted((i for i, value in enumerate(post) if value < STAT_CAP), key=post.__getitem__)
        while recipients and overflow:
            allocation = recipients[:overflow]
            for i in allocation:
                post[i] += 1
            overflow -= len(allocation)
            recipients = [i for i in recipients if post[i] < STAT_CAP]
    return tuple(post)


class _Node:
    __slots__ = ("vector", "used", "ids", "needs", "fees", "donor_cost", "missing", "material_cost",
                 "short", "known", "lower_bound", "fusions_left", "bound_key", "order", "doomed")

    def __init__(self, vector, used, ids, needs, fees, donor_cost, missing, material_cost, short, known,
                 lower_bound, fusions_left, bound_key, order, doomed):
        self.vector = vector
        self.used = used
        self.ids = ids
        self.needs = needs
        self.fees = fees
        self.donor_cost = donor_cost
        self.missing = missing
        self.material_cost = material_cost
        self.short = short
        self.known = known
        self.lower_bound = lower_bound
        self.fusions_left = fusions_left
        self.bound_key = bound_key
        self.order = order
        self.doomed = doomed


class _Outcome:
    __slots__ = ("best", "fallback", "missing_inputs", "evaluations", "truncated", "proven_lower_bound",
                 "transition")

    def __init__(self, best, fallback, missing_inputs, evaluations, truncated, proven_lower_bound, transition):
        self.best = best
        self.fallback = fallback
        self.missing_inputs = missing_inputs
        self.evaluations = evaluations
        self.truncated = truncated
        self.proven_lower_bound = proven_lower_bound
        self.transition = transition


def _search(target, names, eligible, recipe, rule_profile, fee_table, core_rate_table, scenario_fee, book,
            goals, weights, budget, maximize, max_evaluations, max_seconds):
    """Branch-and-bound over donor sequences with the planner's exact selection keys.

    Fully priced routes compete on (cash, steps, donor IDs), or on
    (-weighted gain, cash, steps, donor IDs) for the gain objective. When no
    fully priced route exists, the fallback is the incomplete route with the
    smallest (-weighted gain, steps, donor IDs), as before.

    A node is "doomed" once it has a missing-cost reason. Missing fees,
    prices and recipes persist along a route, and needs only grow, so no
    fully priced route lies below such a node. Doomed nodes are expanded
    only if the rest of the search finds no fully priced route, which keeps
    the fallback exact.

    Missing inputs are reasons found on evaluated route prefixes that are
    within the budget, can still meet the goals, and are not ruled out by
    the returned route's bound.
    """
    cap = STAT_CAP
    n = len(names)
    capped = (cap,) * n
    root = tuple(target["stats"][name] for name in names)
    goal_items = tuple((i, goals[name]) for i, name in enumerate(names) if name in goals)
    weight_items = tuple((i, weights[name]) for i, name in enumerate(names) if weights.get(name))
    base_score = sum(weight * root[i] for i, weight in weight_items)

    def reached(vector):
        for i, goal in goal_items:
            if vector[i] < goal:
                return False
        return True

    def gain(vector):
        return sum(weight * vector[i] for i, weight in weight_items) - base_score

    count = len(eligible)
    donor_ids = [donor["id"] for donor in eligible]
    prices = [donor.get("price_C") for donor in eligible]
    everyone = (1 << count) - 1
    cheapest_first = sorted((price or 0, 1 << j) for j, price in enumerate(prices))

    # above[i][v]: donors that give stat i a nominal +2 while it is at v (Peerless, or a higher roll).
    above = []
    for name in names:
        by_roll = [0] * (cap + 2)
        for j, donor in enumerate(eligible):
            roll = cap if donor["quality"] == "peerless" else donor["stats"].get(name, -1)
            if roll > 0:
                by_roll[roll] |= 1 << j
        masks, reaching = [0] * (cap + 1), 0
        for value in range(cap, -1, -1):
            reaching |= by_roll[value + 1]
            masks[value] = reaching
        above.append(masks)

    def plus_two_mask(vector, used):
        unused = everyone & ~used
        mask = 0
        for i, value in enumerate(vector):
            if value < cap and above[i][value] & unused:
                mask |= 1 << i
        return mask

    # Material bound: valid only when every future step's material recipe is known, so that each
    # future fusion certainly adds its Bindings and Cores to the priced requirements.
    bindings = recipe.get("bindings")
    core_id = recipe.get("core_id")
    core_rate = recipe.get("cores_per_charged_stat")

    def identifier(value):
        return isinstance(value, str) and bool(value.strip())

    material_bound = (
        isinstance(bindings, dict)
        and all(identifier(bindings.get(name)) for name, roll in zip(names, root) if roll < cap)
        and identifier(core_id) and type(core_rate) is int and core_rate > 0
    )
    binding_of = [bindings.get(name) if material_bound else None for name in names]
    core_rate_floor = min([core_rate, *core_rate_table.values()]) if material_bound else 0

    def future_needs(counts, charged):
        if not material_bound:
            return ()
        units = {}
        for i, times in enumerate(counts):
            if times:
                material = binding_of[i]
                units[material] = units.get(material, 0) + BINDINGS_PER_UPGRADED_STAT * times
        if charged:
            units[core_id] = units.get(core_id, 0) + charged * core_rate_floor
        return tuple(units.items())

    # Fee bound: the scenario fee, or the template formula on the weakest-donor trajectory, each
    # capped by the cheapest supplied preview fee because a preview overrides both.
    table_floor = min(fee_table.values()) if fee_table else None
    status = rule_profile.get("status")
    if scenario_fee is not None:
        fee_mode = "fixed"
        step_fee_floor = scenario_fee if table_floor is None else min(scenario_fee, table_floor)
    elif (table_floor == 0 or rule_profile.get("fee_model") != _MEAN_FEE_MODEL
          or status not in ("resolved", "unsupported_stat_rolls")):
        fee_mode, step_fee_floor = "zero", 0
    else:
        fee_mode, step_fee_floor = "mean", 0
    always_resolves = status == "resolved"

    keyed = bool(fee_table) or bool(core_rate_table)
    recipes, transitions = {}, {}

    def recipe_at(vector, stats=None):
        resolved = recipes.get(vector)
        if resolved is None:
            stats = dict(zip(names, vector)) if stats is None else stats
            resolved = recipes[vector] = resolve_recipe({**target, "stats": stats}, recipe)[0]
        return resolved

    def transition(vector, j):
        """Cached (rolls after, material requirements or None, fee or None) for donor j; same rules as extend()."""
        key = (vector, j)
        hit = transitions.get(key)
        if hit is None:
            stats = dict(zip(names, vector))
            result = step({**target, "stats": stats}, eligible[j])
            step_recipe = recipe_at(vector, stats)
            preview = preview_key(stats, donor_ids[j]) if keyed else None
            if keyed and preview in core_rate_table:
                step_recipe = {**step_recipe, "cores_per_charged_stat": core_rate_table[preview]}
            try:
                requirements = tuple(material_requirements(result, step_recipe).items())
            except ValueError:
                requirements = None
            fee = fee_table.get(preview, scenario_fee) if keyed else scenario_fee
            if fee is None:
                fee = step_recipe.get("profile_fee_C")
            hit = transitions[key] = (tuple(result["final_stats"].values()), requirements, fee)
        return hit

    fusions_cache, path_cache = {}, {}

    def fusions_needed(vector, plus_two):
        """Fusions until the goals on the optimistic trajectory, and the materials they must use."""
        key = (vector, plus_two)
        hit = fusions_cache.get(key)
        if hit is None:
            counts, charged, current, fusions = [0] * n, 0, vector, 0
            while not reached(current):
                if current == capped:
                    fusions = _UNREACHABLE
                    break
                for i, value in enumerate(current):
                    if value < cap:
                        counts[i] += 1
                        if not plus_two >> i & 1:
                            charged += 1
                current = _synthetic_step(current, plus_two)
                fusions += 1
            future = () if fusions == _UNREACHABLE else future_needs(counts, charged)
            hit = fusions_cache[key] = (fusions, future)
        return hit

    def optimistic_path(vector, plus_two):
        """Gain and future materials after each optimistic fusion, up to all stats capped."""
        key = (vector, plus_two)
        hit = path_cache.get(key)
        if hit is None:
            counts, charged, current = [0] * n, 0, vector
            fusions = 0 if reached(vector) else _UNREACHABLE
            gains, futures = [gain(vector)], [()]
            while current != capped:
                for i, value in enumerate(current):
                    if value < cap:
                        counts[i] += 1
                        if not plus_two >> i & 1:
                            charged += 1
                current = _synthetic_step(current, plus_two)
                gains.append(gain(current))
                futures.append(future_needs(counts, charged))
                if fusions == _UNREACHABLE and reached(current):
                    fusions = len(gains) - 1
            hit = path_cache[key] = (fusions, gains, futures)
        return hit

    fee_by_total, weak_paths = {}, {}

    def fee_bound(vector, fusions):
        if not fusions or fee_mode == "zero":
            return 0
        if fee_mode == "fixed":
            return fusions * step_fee_floor
        if not always_resolves and recipe_at(vector).get("profile_fee_C") is None:
            return 0  # Rolls below the template range: the formula may apply later, so assume nothing.
        entry = weak_paths.get(vector)
        if entry is None:
            entry = weak_paths[vector] = [[0], vector]
        totals = entry[0]
        while len(totals) <= fusions:
            current = entry[1]
            total = sum(current)
            fee = fee_by_total.get(total)
            if fee is None:
                stats = dict(zip(names, current))
                fee = fee_by_total[total] = resolve_recipe({**target, "stats": stats}, recipe)[0].get("profile_fee_C") or 0
            if table_floor is not None and table_floor < fee:
                fee = table_floor
            totals.append(totals[-1] + fee)
            entry[1] = _synthetic_step(current, 0)
        return totals[fusions]

    def cheapest(used, fusions):
        total = 0
        for price, bit in cheapest_first:
            if not fusions:
                break
            if not used & bit:
                total += price
                fusions -= 1
        return total

    known_cost, capacity = book.known_cost, book.capacity

    def material_extra(needs, future):
        extra = 0
        for material, units in future:
            held = needs.get(material, 0)
            extra += known_cost(material, held + units) - known_cost(material, held)
        return extra

    def bound(vector, used, depth, needs, known):
        """(fusions still needed, lower bound on known cash) or None when the goals are out of reach."""
        fusions, future = fusions_needed(vector, plus_two_mask(vector, used))
        if fusions > count - depth:
            return None
        if not fusions:
            return 0, known
        return fusions, known + fee_bound(vector, fusions) + cheapest(used, fusions) + material_extra(needs, future)

    def gain_bound(vector, used, depth, needs, known):
        """(fusions for goals, cash lower bound, gain upper bound, affordable fusions) or None."""
        fusions, gains, futures = optimistic_path(vector, plus_two_mask(vector, used))
        left = count - depth
        if fusions > left:
            return None

        def cost(k):
            if not k:
                return known
            return known + fee_bound(vector, k) + cheapest(used, k) + material_extra(needs, futures[k])

        lower = cost(fusions)
        if lower > budget:
            return None
        most, top = fusions, min(left, len(gains) - 1)
        while most < top and cost(most + 1) <= budget:
            most += 1
        return fusions, lower, gains[most], most

    best = fallback = best_key = fallback_key = None
    reason_keys = {}

    def offer(vector, ids, needs, known, reasons, score):
        nonlocal best, best_key, fallback, fallback_key
        if reasons is None:
            key = (-score, known, len(ids), ids) if maximize else (known, len(ids), ids)
            if best_key is None or key < best_key:
                best_key, best = key, (ids, vector, needs, known, frozenset())
        else:
            key = (-score, len(ids), ids)
            if fallback_key is None or key < fallback_key:
                fallback_key, fallback = key, (ids, vector, needs, known, reasons)

    def note(reasons, key):
        for reason in reasons:
            seen = reason_keys.get(reason)
            if seen is None or key < seen:
                reason_keys[reason] = key

    table = {}

    def dominated(vector, used, fees, needs, missing, ids):
        """Exact dominance among prefixes with identical rolls and donors, hence identical futures.

        A stored prefix with no higher fees, needs or missing reasons is at least as good for every
        continuation; it wins ties with a smaller ID prefix. Once a fully priced route exists the
        fallback can no longer be returned, so a strictly lower fee total also suffices.
        """
        key = (vector, used)
        entries = table.get(key)
        if entries is None:
            table[key] = [(fees, needs, missing, ids)]
            return False
        settled = best_key is not None
        for seen_fees, seen_needs, seen_missing, seen_ids in entries:
            if (seen_fees <= fees and seen_missing <= missing
                    and (seen_ids < ids or (settled and seen_fees < fees))
                    and all(units <= needs.get(material, 0) for material, units in seen_needs.items())):
                return True
        entries.append((fees, needs, missing, ids))
        return False

    def evaluate(node, j):
        """Price one child, record it if it meets the goals, and return it if it should be expanded."""
        vector, requirements, fee = transition(node.vector, j)
        price = prices[j]
        missing = node.missing
        if requirements is None or fee is None or price is None:
            added = set()
            if requirements is None:
                added.add("material_recipe")
            if fee is None:
                added.add("fixed_fusion_fee")
            if price is None:
                added.add("donor_price:" + donor_ids[j])
            if not added <= missing:
                missing = missing | added
        fees = node.fees + (fee or 0)
        donor_cost = node.donor_cost + (price or 0)
        needs, material_cost, short = node.needs, node.material_cost, node.short
        if requirements:
            needs = dict(needs)
            for material, units in requirements:
                held = needs.get(material, 0)
                total = held + units
                needs[material] = total
                material_cost += known_cost(material, total) - known_cost(material, held)
                limit = capacity(material)
                if limit is not None and total > limit and material not in short:
                    short = short | {material}
        known = fees + donor_cost + material_cost
        if budget is not None and known > budget:
            return None  # Known costs only grow along a route.
        ids = node.ids + (donor_ids[j],)
        depth = len(ids)
        used = node.used | 1 << j
        reasons = None
        if missing or short:
            reasons = missing | {"material_quote:" + material for material in short} if short else missing
        own_key = None
        if reached(vector):
            score = gain(vector) if weight_items else 0
            offer(vector, ids, needs, known, reasons, score)
            if not maximize:
                if reasons:
                    note(reasons, (known, depth, ids))
                return None
            own_key = (-score, known, depth, ids)
        if depth == count or vector == capped:
            if reasons and own_key:
                note(reasons, own_key)
            return None
        if maximize:
            limits = gain_bound(vector, used, depth, needs, known)
            if limits is None or not limits[3]:
                if reasons and own_key:
                    note(reasons, own_key)
                return None
            fusions, lower, upper, _ = limits
            bound_key = (-upper, lower, depth + fusions, ids)
            order = (-upper, lower, fusions, j)
        else:
            limits = bound(vector, used, depth, needs, known)
            if limits is None:
                return None
            fusions, lower = limits
            if budget is not None and lower > budget:
                return None
            bound_key = (lower, depth + fusions, ids)
            order = (lower, fusions, j)
        if reasons:
            note(reasons, bound_key)
        if best_key is not None and bound_key > best_key:
            return None
        if dominated(vector, used, fees, needs, missing, ids):
            return None
        return _Node(vector, used, ids, needs, fees, donor_cost, missing, material_cost, short, known,
                     lower, fusions, bound_key, order, reasons is not None)

    evaluations = 0
    truncated = False
    frontier = None
    deferred = []
    by_order = attrgetter("order")

    def unexplored(node):
        nonlocal frontier
        if (best_key is None or node.bound_key is None or node.bound_key <= best_key) and (
                frontier is None or node.lower_bound < frontier):
            frontier = node.lower_bound

    def expand(node, late):
        nonlocal evaluations, truncated
        used = node.used
        children = []
        for j in range(count):
            if used >> j & 1:
                continue
            if evaluations >= max_evaluations or monotonic() - start >= max_seconds:
                truncated = True
                if not late:
                    unexplored(node)
                return
            evaluations += 1
            child = evaluate(node, j)
            if child is not None:
                (deferred if child.doomed and not late else children).append(child)
        children.sort(key=by_order)
        for index, child in enumerate(children):
            if best_key is not None and child.bound_key > best_key:
                continue
            expand(child, late)
            if truncated:
                if not late:
                    for rest in children[index + 1:]:
                        unexplored(rest)
                return

    start = monotonic()
    if reached(root):
        offer(root, (), {}, 0, None, 0)
    if count and root != capped and (maximize or not reached(root)):
        root_node = _Node(root, 0, (), {}, 0, 0, frozenset(), 0, frozenset(), 0, 0, 0, None, None, False)
        if maximize:
            limits = gain_bound(root, 0, 0, {}, 0)
            explore = limits is not None and limits[3] > 0
        else:
            limits = bound(root, 0, 0, {}, 0)
            explore = limits is not None and (budget is None or limits[1] <= budget)
        if explore:
            root_node.lower_bound = limits[1]
            expand(root_node, False)
            if best_key is None and not truncated:
                # No fully priced route exists; search the deferred routes for the exact fallback.
                deferred.sort(key=by_order)
                for node in deferred:
                    expand(node, True)
                    if truncated:
                        break

    proven = None
    if truncated and not maximize:
        candidates = [value for value in (best_key[0] if best_key else None, frontier) if value is not None]
        proven = min(candidates) if candidates else None
    if best_key is not None:
        missing_inputs = {reason for reason, key in reason_keys.items() if key <= best_key}
    else:
        missing_inputs = set(reason_keys)
    return _Outcome(best, fallback, missing_inputs, evaluations, truncated, proven, transition)


def plan(
    target: dict,
    donors: list[dict],
    recipe: dict | None = None,
    inventory: dict | None = None,
    quotes: dict | None = None,
    core_fallbacks: dict | None = None,
    goals: dict | None = None,
    budget_C: int | None = None,
    weights: dict | None = None,
    objective: str = "min_cash_to_targets",
    max_evaluations: int = 15_000,
    max_seconds: float = 4.0,
) -> dict:
    """Optimize supplied prices with observed template rules and explicit overrides.

    The result is exact under the supplied model and candidates when
    search_truncated is false. A truncated minimum-cash search also returns
    proven_lower_bound_C: no fully priced route can cost less. missing_inputs
    lists only reasons that could still change the answer, meaning reasons
    on route prefixes not already ruled out by the returned route's bound.
    """
    if not isinstance(target, dict) or target.get("world") != "persistent":
        raise ValueError("Fusion is only supported in Persistent")
    if target.get("quality") != "legendary":
        raise ValueError("Only Legendary targets up to 200 are supported")
    if not isinstance(objective, str) or objective not in OBJECTIVES:
        raise ValueError("Unknown objective")
    if not isinstance(donors, list) or len(donors) > 20:
        raise ValueError("Supply at most 20 distinct donor candidates")
    recipe = {} if recipe is None else recipe
    if not isinstance(recipe, dict):
        raise ValueError("A recipe object is required")
    if not isinstance(inventory, dict) or not isinstance(quotes, dict):
        raise ValueError("Inventory and quotes must be objects")
    if len(inventory) > 100 or len(quotes) > 100:
        raise ValueError("Inventory and quote inputs have a 100-material limit")
    if any(not isinstance(book, list) or len(book) > 50 for book in quotes.values()):
        raise ValueError("A quote may have at most 50 seller levels")
    max_evaluations = _nonnegative(max_evaluations, "max_evaluations", 30_000)
    if max_evaluations == 0:
        raise ValueError("max_evaluations must be positive")
    if type(max_seconds) not in (int, float) or not math.isfinite(max_seconds) or not .01 <= max_seconds <= 4.0:
        raise ValueError("max_seconds must be finite and between 0.01 and 4")
    if budget_C is not None:
        _nonnegative(budget_C, "budget")
    elif objective == "max_gain_under_budget":
        raise ValueError("The gain objective requires a budget")

    stats = target.get("stats")
    if not isinstance(stats, dict) or not 0 < len(stats) <= 30:
        raise ValueError("The target must have 1–30 ordered base stats")
    if any(not isinstance(k, str) or not k or len(k) > 100 for k in stats):
        raise ValueError("Invalid target stat identifier")
    for value in stats.values():
        _nonnegative(value, "base stat", 200)
    for key in ("id", "template", "slot"):
        if not isinstance(target.get(key), str) or not target[key].strip():
            raise ValueError("Target equipment identity, template and slot are required")
    _nonnegative(target.get("upgrade_level"), "target upgrade level")
    if target.get("salvaged", False):
        raise ValueError("Salvaged targets are not supported")
    goals = {} if goals is None else goals
    weights = {} if weights is None else weights
    if not isinstance(goals, dict) or not isinstance(weights, dict):
        raise ValueError("Goals and weights must be objects")
    if (goals.keys() | weights.keys()) - stats.keys():
        raise ValueError("Goal or weight references an unknown stat")
    for value in goals.values():
        _nonnegative(value, "goal stat", 200)
    for value in weights.values():
        _nonnegative(value, "weight", 1000)
    if objective == "min_cash_to_targets" and not goals:
        raise ValueError("Specify at least one target attribute minimum")
    if objective == "max_gain_under_budget" and not any(weights.values()):
        raise ValueError("The gain objective requires positive stat weights")

    recipe, rule_profile = resolve_recipe(target, recipe)
    fee_table = recipe.get("fee_by_preview", {})
    if not isinstance(fee_table, dict) or len(fee_table) > 500:
        raise ValueError("fee_by_preview must be an object with at most 500 entries")
    for fee in fee_table.values():
        _nonnegative(fee, "state fee")
    core_rate_table = recipe.get("cores_per_charged_stat_by_preview", {})
    if not isinstance(core_rate_table, dict) or len(core_rate_table) > 500:
        raise ValueError("The per-preview Core table must have at most 500 entries")
    for rate in core_rate_table.values():
        if not _nonnegative(rate, "preview Core quantity", 10**9):
            raise ValueError("The per-preview Core quantity must be positive")
    scenario_fee = recipe.get("fixed_fee_C")
    if scenario_fee is not None:
        _nonnegative(scenario_fee, "scenario fee")
    # These are fixed game fallback rates for the verified Legendary core IDs.
    # An unrelated material cannot be assigned the Core fallback.
    fallback = {}
    item_id = recipe.get("core_id")
    if item_id is not None:
        if not isinstance(item_id, str) or item_id not in CORE_CASH:
            raise ValueError("Supply a verified Legendary Core ID")
        fallback[item_id] = CORE_CASH[item_id]
    if core_fallbacks is not None and core_fallbacks != fallback:
        raise ValueError("Core fallback must match the verified Core ID and rate")
    # Validate supplied inventory and quote types even when the target is already met.
    price_requirements({}, inventory, quotes, fallback)
    book = MaterialBook(inventory, quotes, fallback)

    ids = {target["id"]}
    eligible = []
    excluded = []
    for donor in donors:
        if not isinstance(donor, dict) or not isinstance(donor.get("id"), str):
            raise ValueError("Every donor needs a physical equipment ID")
        if donor["id"] in ids:
            raise ValueError("Duplicate donor or target equipment ID")
        ids.add(donor["id"])
        if donor.get("world") != "persistent":
            raise ValueError("Do not mix worlds in a fusion plan")
        cost = donor.get("price_C")
        price_basis = donor.get("price_basis", "user_supplied")
        if not isinstance(price_basis, str) or price_basis not in PRICE_BASES:
            raise ValueError("Unknown donor price basis")
        if cost is not None:
            _nonnegative(cost, "donor cost")
        if price_basis == "owned" and cost != 0:
            raise ValueError("An owned donor must have zero new acquisition cost")
        if all(value == 200 for value in stats.values()):
            continue
        try:
            step(target, donor)
        except ValueError as exc:
            excluded.append({"id": donor["id"], "reason": str(exc)})
        else:
            eligible.append(donor)
    eligible.sort(key=lambda d: (d.get("price_C") is None, d.get("price_C") or 0, d["id"]))

    def score(vector):
        return sum(weight * (vector[name] - stats[name]) for name, weight in weights.items())

    def satisfies(vector):
        return all(vector[k] >= v for k, v in goals.items())

    def extend(vector, donor, needs, fees, donor_cost, missing):
        result = step({**target, "stats": vector}, donor)
        next_needs = Counter(needs)
        next_missing = set(missing)
        key = preview_key(vector, donor["id"])
        step_recipe, _ = resolve_recipe({**target, "stats": vector}, recipe)
        if key in core_rate_table:
            step_recipe = {**step_recipe, "cores_per_charged_stat": core_rate_table[key]}
        try:
            next_needs.update(material_requirements(result, step_recipe))
        except ValueError:
            next_missing.add("material_recipe")
        fee = fee_table.get(key, scenario_fee)
        fee_source = "game_preview" if key in fee_table else "user_scenario"
        if fee is None:
            fee = step_recipe.get("profile_fee_C")
            fee_source = "observed_template_formula" if fee is not None else "unknown"
        if fee is None:
            next_missing.add("fixed_fusion_fee")
        price = donor.get("price_C")
        if price is None:
            next_missing.add("donor_price:" + donor["id"])
        detail = {
            "donor_id": donor["id"],
            "before": vector,
            **result,
            "fixed_fee_C": fee,
            "fee_source": fee_source,
            "donor_price_C": price,
            "donor_price_basis": donor.get("price_basis", "user_supplied"),
        }
        return detail, next_needs, fees + (fee or 0), donor_cost + (price or 0), next_missing

    def price_state(needs, fees, donor_cost, missing):
        priced = price_requirements(dict(needs), inventory, quotes, fallback)
        reasons = set(missing)
        reasons.update("material_quote:" + k for k in priced["missing"])
        # The uncovered units contribute zero under the supplied, frozen depth.
        lower_bound = fees + donor_cost + priced["core_cash_C"] + sum(
            row["cost_C"] for row in priced["purchases"]
        )
        return (None if reasons else lower_bound), lower_bound, priced, sorted(reasons)

    outcome = _search(
        target, list(stats), eligible, recipe, rule_profile, fee_table, core_rate_table, scenario_fee, book,
        goals, weights, budget_C, objective == "max_gain_under_budget", max_evaluations, max_seconds,
    )
    chosen = outcome.best or outcome.fallback
    record = None
    if chosen is not None:
        # Replay the chosen sequence from the original state with the model functions, then check
        # that the search's cached transitions and cost curves agree with the replay.
        route, final_vector, final_needs, final_known, final_reasons = chosen
        vector, needs, fees, donor_cost, missing = dict(stats), Counter(), 0, 0, set()
        by_id = {d["id"]: (j, d) for j, d in enumerate(eligible)}
        path = []
        for donor_id in route:
            if any(row["donor_id"] == donor_id for row in path):
                raise RuntimeError("Fusion plan repeated a physical donor")
            index, donor = by_id[donor_id]
            searched_vector, _, searched_fee = outcome.transition(tuple(vector.values()), index)
            detail, needs, fees, donor_cost, missing = extend(vector, donor, needs, fees, donor_cost, missing)
            if tuple(detail["final_stats"].values()) != searched_vector or detail["fixed_fee_C"] != searched_fee:
                raise RuntimeError("Fusion step failed replay verification")
            path.append(detail)
            vector = detail["final_stats"]
        cash, lower_bound, priced, reasons = price_state(needs, fees, donor_cost, missing)
        if (
            tuple(vector.values()) != final_vector or not satisfies(vector)
            or dict(needs) != final_needs or lower_bound != final_known
            or reasons != sorted(final_reasons) or cash != (None if reasons else final_known)
            or (budget_C is not None and lower_bound > budget_C)
        ):
            raise RuntimeError("Fusion plan failed replay verification")
        record = {
            "final_stats": vector, "steps": path, "cash_cost_C": cash,
            "known_cash_lower_bound_C": lower_bound,
            "budget_remaining_C": budget_C - cash if budget_C is not None and cash is not None else None,
            "requirements": dict(needs), "materials": priced,
            "fixed_fees_C": fees if "fixed_fusion_fee" not in reasons else None,
            "donor_cost_C": donor_cost if not any(x.startswith("donor_price:") for x in reasons) else None,
            "weighted_gain": score(vector), "missing_costs": reasons,
            "uses_historical_donor_estimate": any(
                row["donor_price_basis"] in {"historical_estimate", "historical_completed_sale", "historical_unsold_assumption"} for row in path
            ),
        }

    any_missing = outcome.missing_inputs
    truncated = outcome.truncated
    incomplete_inputs = bool(any_missing or excluded)
    if outcome.best:
        status = "feasible_under_inputs"
    elif outcome.fallback or incomplete_inputs:
        status = "pricing_or_input_incomplete"
    elif truncated:
        status = "no_feasible_plan_found"
    else:
        status = "infeasible_within_supplied_inputs"
    return {
        "world": "persistent", "objective": objective, "status": status,
        "execution_readiness": "unverified",
        "optimality": "incomplete" if truncated or incomplete_inputs else "exact_within_supplied_model_and_candidates",
        "evaluations": outcome.evaluations, "search_truncated": truncated,
        "proven_lower_bound_C": outcome.proven_lower_bound,
        "overflow_policy": OVERFLOW_POLICY,
        "rule_profile": rule_profile,
        "fee_policy": "user_supplied_scenario" if scenario_fee is not None else (
            "template_formula_with_preview_overrides" if recipe.get("profile_fee_C") is not None
            else "supplied_preview_quotes_only"
        ),
        "excluded_candidates": excluded, "missing_inputs": sorted(any_missing),
        "candidate_count": len(eligible), "plan": record,
    }
