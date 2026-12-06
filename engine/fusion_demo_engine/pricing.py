"""Price aggregate material requirements for one fusion plan, without I/O."""

from bisect import bisect_left

_BINDINGS_PER_UPGRADED_STAT = 10
BINDINGS_PER_UPGRADED_STAT = _BINDINGS_PER_UPGRADED_STAT


def _object(value: object, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _nonnegative_int(value: object, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"{label} must be a nonnegative integer")
    return value


def _counts(value: object, label: str) -> dict[str, int]:
    return {
        _identifier(key, f"{label} ID"): _nonnegative_int(count, label)
        for key, count in _object(value, label).items()
    }


def _stats(value: object, label: str) -> set[str]:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be a list of stat IDs")
    result = {_identifier(stat, f"{label} stat ID") for stat in value}
    if len(result) != len(value):
        raise ValueError(f"{label} must not contain duplicate stats")
    return result


def _quote_levels(value: object) -> dict[str, list[tuple[int, int]]]:
    result = {}
    for material, levels in _object(value, "quotes").items():
        _identifier(material, "quote material ID")
        if not isinstance(levels, list):
            raise ValueError("quote depth must be a list of [price_C, available_qty] levels")
        checked = []
        for level in levels:
            if not isinstance(level, list) or len(level) != 2:
                raise ValueError("each quote level must be [price_C, available_qty]")
            checked.append((
                _nonnegative_int(level[0], "quote unit price in C"),
                _nonnegative_int(level[1], "quote available quantity"),
            ))
        result[material] = sorted(checked, key=lambda level: level[0])
    return result


def price_requirements(
    requirements: dict[str, int],
    inventory: dict[str, int],
    quotes: dict[str, list[list[int]]],
    core_fallbacks: dict[str, int] | None = None,
) -> dict:
    """Use owned stock, then market depth, then any configured Core cash rate.

    Inputs cover the whole plan. Quote levels are units priced in C, not a
    whole-pack price. Core fallback rates are supplied by the caller for the
    scenario; they never override owned stock and are not market quotes.
    """
    required = _counts(requirements, "requirements")
    owned = _counts(inventory, "inventory")
    depth = _quote_levels(quotes)
    fallback_rates = {} if core_fallbacks is None else _counts(core_fallbacks, "Core cash rates")
    purchases = []
    missing = {}
    inventory_used = {}
    market_cost = 0
    core_cash = 0

    for material, quantity in sorted(required.items()):
        use_owned = min(quantity, owned.get(material, 0))
        if use_owned:
            inventory_used[material] = use_owned
        remaining = quantity - use_owned
        fallback = fallback_rates.get(material)
        for price, available in depth.get(material, []):
            if remaining == 0 or (fallback is not None and price >= fallback):
                break
            buy = min(remaining, available)
            if buy:
                cost = buy * price
                purchases.append({
                    "material_id": material,
                    "quantity": buy,
                    "unit_price_C": price,
                    "cost_C": cost,
                })
                remaining -= buy
                market_cost += cost
        if remaining:
            if fallback is None:
                missing[material] = remaining
            else:
                core_cash += remaining * fallback

    return {
        "cost_C": None if missing else market_cost + core_cash,
        "purchases": purchases,
        "missing": missing,
        "inventory_used": inventory_used,
        "core_cash_C": core_cash,
    }


class MaterialBook:
    """Validated, pre-sorted cost curves that agree with price_requirements.

    price_requirements prices every material on its own, and each cost is
    nondecreasing in the quantity. A search can therefore price a node one
    material at a time and update only the materials a step changes. The
    book is built once per request; each curve is cumulative over owned
    stock, then the sorted asks below any Core cash rate, then that rate.

    known_cost() counts units beyond capacity() as zero. That matches the
    planner's known lower bound, which never prices a missing quote.
    """

    __slots__ = ("_owned", "_depth", "_fallback", "_curves", "_memo")

    def __init__(self, inventory: dict, quotes: dict, core_fallbacks: dict | None = None):
        self._owned = _counts(inventory, "inventory")
        self._depth = _quote_levels(quotes)
        self._fallback = {} if core_fallbacks is None else _counts(core_fallbacks, "Core cash rates")
        self._curves: dict = {}
        self._memo: dict = {}

    def _curve(self, material: str) -> tuple:
        curve = self._curves.get(material)
        if curve is None:
            fallback = self._fallback.get(material)
            bounds, totals, prices = [self._owned.get(material, 0)], [0], []
            for price, available in self._depth.get(material, []):
                if fallback is not None and price >= fallback:
                    break  # Sorted asks: every later level costs at least as much.
                if available:
                    bounds.append(bounds[-1] + available)
                    totals.append(totals[-1] + available * price)
                    prices.append(price)
            curve = (bounds, totals, prices, fallback)
            self._curves[material] = curve
        return curve

    def capacity(self, material: str) -> int | None:
        """Units covered by stock and asks, or None when a Core cash rate covers any amount."""
        bounds, _, _, fallback = self._curve(material)
        return None if fallback is not None else bounds[-1]

    def known_cost(self, material: str, quantity: int) -> int:
        """Market and Core cash cost of the first `quantity` units; uncovered units add zero."""
        memo = self._memo.get(material)
        if memo is None:
            memo = self._memo[material] = {}
        cost = memo.get(quantity)
        if cost is None:
            bounds, totals, prices, fallback = self._curve(material)
            index = bisect_left(bounds, quantity)
            if index == 0:
                cost = 0
            elif index < len(bounds):
                cost = totals[index - 1] + (quantity - bounds[index - 1]) * prices[index - 1]
            else:
                cost = totals[-1] + ((quantity - bounds[-1]) * fallback if fallback is not None else 0)
            memo[quantity] = cost
        return cost


def material_requirements(step_result: dict, recipe: dict) -> dict[str, int]:
    """Translate one replayed step into material counts with an explicit recipe."""
    step = _object(step_result, "step result")
    recipe = _object(recipe, "material recipe")
    if "upgraded_stats" in step:
        upgraded = _stats(step["upgraded_stats"], "upgraded_stats")
    else:
        gains = _counts(step.get("gains"), "gains")
        upgraded = {stat for stat, gain in gains.items() if gain > 0}
    charged = _stats(step.get("core_stats"), "core_stats")
    if not charged <= upgraded:
        raise ValueError("core_stats must refer to upgraded stats")

    required: dict[str, int] = {}
    if upgraded:
        bindings = _object(recipe.get("bindings"), "Binding recipe")
        for stat in sorted(upgraded):
            material = _identifier(bindings.get(stat), f"Binding mapping for {stat}")
            required[material] = required.get(material, 0) + _BINDINGS_PER_UPGRADED_STAT
    if charged:
        material = _identifier(recipe.get("core_id"), "charged Core material ID")
        per_stat = _nonnegative_int(recipe.get("cores_per_charged_stat"), "Core quantity per charged stat")
        if per_stat == 0:
            raise ValueError("Core quantity per charged stat must be positive")
        required[material] = required.get(material, 0) + len(charged) * per_stat
    return required
