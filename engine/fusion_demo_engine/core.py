"""Pure Persistent fusion simulation for a Legendary target, capped at 200.

Saved rapier and Tower Shield previews support sorting after base gains and
giving each eligible stat a point before giving any a second. Game stat
order breaks ties in the saved examples. A Power Armor preview confirms
that a sole remaining stat can receive multiple points. Further saved
previews confirm that remaining points continue to eligible stats after
other recipients reach the cap.
"""

from typing import TypedDict


STAT_CAP = 200
OVERFLOW_POLICY = "post_gain_lowest_first_one_per_stat_per_round"
PRIMARY_ATTRIBUTES = frozenset({"Strength", "Dexterity", "Endurance", "Agility", "Intelligence", "Wisdom"})


class StepResult(TypedDict):
    final_stats: dict[str, int]
    gains: dict[str, int]
    nominal: dict[str, int]
    core_stats: list[str]
    overflow: list[str]


def _validate_equipment(equipment: dict, role: str) -> dict[str, int]:
    if type(equipment) is not dict:
        raise ValueError(f"{role} must be an equipment object")

    for field in ("id", "world", "template", "slot", "quality"):
        value = equipment.get(field)
        if type(value) is not str or not value.strip() or value != value.strip():
            raise ValueError(f"{role}.{field} must be a nonempty, trimmed string")

    if equipment["world"] != "persistent":
        raise ValueError(f"{role} must be in the persistent world")
    if equipment["quality"] not in ("legendary", "peerless"):
        raise ValueError(f"{role}.quality must be legendary or peerless")

    upgrade_level = equipment.get("upgrade_level")
    if type(upgrade_level) is not int or upgrade_level < 0:
        raise ValueError(f"{role}.upgrade_level must be a nonnegative integer")
    for flag in ("salvaged", "locked", "protected"):
        if flag in equipment and type(equipment[flag]) is not bool:
            raise ValueError(f"{role}.{flag} must be a boolean")

    stats = equipment.get("stats")
    if type(stats) is not dict or not 1 <= len(stats) <= 30:
        raise ValueError(f"{role}.stats must contain 1–30 ordered stats")
    for stat, value in stats.items():
        if type(stat) is not str or not stat.strip() or stat != stat.strip():
            raise ValueError(f"{role}.stats must use nonempty, trimmed stat IDs")
        if type(value) is not int or not 0 <= value <= STAT_CAP:
            raise ValueError(f"{role} stat rolls must be integers from 0 to {STAT_CAP}")
    return stats


def step(target: dict, donor: dict) -> StepResult:
    """Simulate one eligible fusion without mutating either input.

    ``nominal`` contains the base branch (0, 1, or 2) before capping or
    overflow. ``gains`` contains actual deltas. ``core_stats`` identifies
    uncapped stats in the nominal +1 branch; it does not specify a Core
    quantity or price. ``overflow`` lists recipients in allocation order,
    including repeats when one stat receives more than one point.
    """
    target_stats = _validate_equipment(target, "target")
    donor_stats = _validate_equipment(donor, "donor")

    if target["quality"] != "legendary":
        raise ValueError("the target must be legendary")
    if target.get("salvaged", False):
        raise ValueError("salvaged targets are not supported")
    if all(value == STAT_CAP for value in target_stats.values()):
        raise ValueError("the target has already reached the stat cap")
    if target["id"] == donor["id"]:
        raise ValueError("target and donor must be distinct equipment")
    if target["template"] != donor["template"] or target["slot"] != donor["slot"]:
        raise ValueError("target and donor must have the same template and slot")
    # The game allows same-template shields with different primary attributes.
    if (target_stats.keys() ^ donor_stats.keys()) - PRIMARY_ATTRIBUTES:
        raise ValueError("target and donor must have the same non-primary stats")
    if tuple(stat for stat in target_stats if stat in donor_stats) != tuple(
        stat for stat in donor_stats if stat in target_stats
    ):
        raise ValueError("shared target and donor stats must use the same order")
    if donor["upgrade_level"] != 0:
        raise ValueError("upgraded donors are not supported")
    if donor.get("locked", False) or donor.get("protected", False):
        raise ValueError("locked or protected equipment cannot be used as a donor")
    if donor.get("salvaged", False):
        raise ValueError("salvaged donors require an unsupported material recipe")

    peerless_donor = donor["quality"] == "peerless"
    nominal: dict[str, int] = {}
    final_stats: dict[str, int] = {}
    core_stats: list[str] = []
    overflow_points = 0
    for stat, initial in target_stats.items():
        if initial == STAT_CAP:
            overflow_points += 1
            gain = 0
        elif peerless_donor or donor_stats.get(stat, -1) > initial:
            gain = 2
        else:
            gain = 1
            core_stats.append(stat)
        nominal[stat] = gain
        final_stats[stat] = min(STAT_CAP, initial + gain)

    overflow: list[str] = []
    if overflow_points:
        recipients = sorted(
            (stat for stat, value in final_stats.items() if value < STAT_CAP),
            key=final_stats.__getitem__,
        )
        while recipients and overflow_points:
            allocation = recipients[:overflow_points]
            for stat in allocation:
                final_stats[stat] += 1
            overflow.extend(allocation)
            overflow_points -= len(allocation)
            recipients = [stat for stat in recipients if final_stats[stat] < STAT_CAP]

    return {
        "final_stats": final_stats,
        "gains": {stat: final_stats[stat] - initial for stat, initial in target_stats.items()},
        "nominal": nominal,
        "core_stats": core_stats,
        "overflow": overflow,
    }
