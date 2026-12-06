"""Fee profiles supported by saved Persistent Legendary fusion previews."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .core import PRIMARY_ATTRIBUTES


RULE_VERSION = "persistent-legendary-20261105"
PHYSICAL_MITIGATIONS = frozenset({"Crushing Mitigation", "Slashing Mitigation", "Piercing Mitigation"})
# Fusion-table order. Saved previews key their stat rows a, b, c, ... in this
# order for every observed template, and the earlier row wins overflow ties.
# Equipment tooltips differ: they list Spell Damage (Affinities) before
# Proficiency, so tooltip order must not be used as fusion order.
FUSION_STAT_ORDER = (
    "Attack Damage", "Attack Accuracy", "Attack Crit Damage",
    "Magic Damage", "Magic Accuracy", "Magic Crit Damage",
    "Physical Mitigation", "Magical Mitigation", "Evade", "Resist", "Block", "Parry",
    "Counter-resist", "Elemental Prof", "Divine Prof", "Supportive Prof",
    "Fire Affinity", "Cold Affinity", "Holy Affinity",
    "Crushing Mitigation", "Slashing Mitigation", "Piercing Mitigation",
    "Strength", "Dexterity", "Endurance", "Agility", "Intelligence", "Wisdom",
)
_FUSION_RANK = {name: rank for rank, name in enumerate(FUSION_STAT_ORDER)}
BINDINGS = {
    "Attack Damage": "60201", "Attack Accuracy": "60202", "Magic Damage": "60203",
    "Magic Accuracy": "60204", "Physical Mitigation": "60205", "Evade": "60206",
    "Block": "60207", "Parry": "60208", "Elemental Prof": "60209", "Divine Prof": "60210",
    "Supportive Prof": "60213", "Fire Affinity": "60215", "Cold Affinity": "60216",
    "Holy Affinity": "60219", "Crushing Mitigation": "60221", "Slashing Mitigation": "60222",
    "Piercing Mitigation": "60223", "Strength": "60230", "Dexterity": "60231",
    "Agility": "60232", "Endurance": "60233", "Intelligence": "60234", "Wisdom": "60235",
    "Magical Mitigation": "60236", "Resist": "60237", "Counter-resist": "60237",
    "Attack Crit Damage": "60238", "Magic Crit Damage": "60239",
}

_CLOTH_STATS = frozenset({"Attack Accuracy", "Magic Accuracy", "Physical Mitigation",
                          "Magical Mitigation", "Evade", "Resist"})
_SHIELD_STATS = frozenset({"Physical Mitigation", "Magical Mitigation", "Block"})
_ONEHAND_STATS = frozenset({"Attack Damage", "Attack Accuracy", "Attack Crit Damage", "Parry"})
_POWER_STATS = frozenset({"Attack Damage", "Attack Accuracy", "Attack Crit Damage",
                         "Physical Mitigation", "Magical Mitigation"})
_SHADE_STATS = frozenset({"Attack Damage", "Attack Accuracy", "Physical Mitigation",
                         "Magical Mitigation", "Evade", "Resist"})
_STAFF_STATS = frozenset({"Attack Damage", "Magic Damage", "Magic Accuracy", "Magic Crit Damage",
                         "Counter-resist", "Elemental Prof", "Divine Prof", "Supportive Prof",
                         "Fire Affinity", "Cold Affinity", "Holy Affinity"})


@dataclass(frozen=True)
class _Profile:
    profile_id: str
    template: str
    slot: str
    display_template: str
    fee_multiplier_C: int
    core_id: str
    cores_per_charged_stat: int | None
    fixed_stats: frozenset[str]
    primary_count: int
    mitigation_count: int = 0


_PROFILES = (
    _Profile("phase_robe", "phase", "robe", "Phase Robe", 15_000, "60422", 5, _CLOTH_STATS, 3, 1),
    _Profile("phase_pants", "phase", "pants", "Phase Pants", 15_000, "60422", 5, _CLOTH_STATS, 3, 1),
    _Profile("phase_shoes", "phase", "shoes", "Phase Shoes", 15_000, "60422", 5, _CLOTH_STATS, 3, 1),
    _Profile("phase_cap", "phase", "cap", "Phase Cap", 15_000, "60422", None, _CLOTH_STATS, 3, 1),
    _Profile("power_armor", "power", "armor", "Power Armor", 15_000, "60422", 5, _POWER_STATS, 3, 3),
    _Profile("force_shield", "force", "shield", "Force Shield", 15_000, "60422", 5, _SHIELD_STATS, 3),
    _Profile("tower_shield", "tower", "shield", "Tower Shield", 5_000, "60422", 1, _SHIELD_STATS, 3),
    _Profile("oak_staff", "oak", "staff", "Oak Staff", 25_000, "60412", 1, _STAFF_STATS, 2),
    _Profile("dagger", "dagger", "mainhand", "Dagger", 15_000, "60402", 1, _ONEHAND_STATS, 2),
    _Profile("rapier", "rapier", "mainhand", "Rapier", 15_000, "60402", 1, _ONEHAND_STATS, 3),
    _Profile("shade_gauntlets", "shade", "gauntlets", "Shade Gauntlets", 15_000, "60422", 5, _SHADE_STATS, 4, 2),
)
_SLOT_ALIASES = {
    "robe": ("robe", "body"), "pants": ("pants", "legs"), "shoes": ("shoes", "feet"),
    "cap": ("cap", "head"), "armor": ("armor", "body", "chest"),
    "shield": ("shield", "offhand"), "staff": ("staff", "weapon_staff", "mainhand"),
    "mainhand": ("mainhand", "weapon_1handed", "one_handed", "1h"),
    "gauntlets": ("gauntlets", "hands"),
}


def _normalized(value: object) -> str:
    return re.sub(r"[ -]+", "_", value.strip().casefold()) if isinstance(value, str) else ""


def _profile_for(target: dict) -> _Profile | None:
    template, slot = _normalized(target.get("template")), _normalized(target.get("slot"))
    for profile in _PROFILES:
        if template in (profile.template, profile.profile_id) and slot in _SLOT_ALIASES[profile.slot]:
            return profile
    return None


def fusion_ordered(stats: dict) -> dict:
    """Return a copy of ``stats`` in fusion-table order.

    Labels outside ``FUSION_STAT_ORDER`` follow the known ones in their
    supplied order; schema validation rejects them separately.
    """
    if not isinstance(stats, dict):
        raise ValueError("Stats must be an object")
    unknown = len(FUSION_STAT_ORDER)
    return dict(sorted(stats.items(), key=lambda item: _FUSION_RANK.get(item[0], unknown)))


def classify_name(name: str) -> dict | None:
    """Identify an observed original equipment name without guessing other templates."""
    if not isinstance(name, str) or len(name) > 240:
        return None
    for profile in _PROFILES:
        pattern = (
            r"(Legendary|Peerless) (?:[A-Za-z][A-Za-z'-]* )?"
            + re.escape(profile.display_template) + r"(?: of [A-Za-z][A-Za-z '-]*)?"
        )
        match = re.fullmatch(pattern, name)
        if match:
            return {"template": profile.template, "slot": profile.slot,
                    "quality": match[1].lower(), "profile_id": profile.profile_id}
    return None


def list_profiles() -> list[dict]:
    """Describe supported template and slot pairs for tool discovery."""
    return [
        {"profile_id": profile.profile_id, "template": profile.template, "slot": profile.slot,
         "display_template": profile.display_template, "fee_multiplier_C": profile.fee_multiplier_C,
         "core_id": profile.core_id, "cores_per_charged_stat": profile.cores_per_charged_stat,
         "rule_version": RULE_VERSION, "source_kind": "saved_game_previews"}
        for profile in _PROFILES
    ]


def resolve_recipe(target: dict, recipe: dict) -> tuple[dict, dict]:
    """Fill known recipe values and compute the fee for this complete target state.

    Explicit preview and scenario fields remain intact. Call again after each
    simulated fusion because the formula depends on the current mean roll.
    """
    if not isinstance(target, dict) or not isinstance(recipe, dict):
        raise ValueError("Target and recipe must be objects")
    resolved = dict(recipe)
    resolved.pop("profile_fee_C", None)
    metadata = {"rule_version": RULE_VERSION, "profile_id": None, "status": "unsupported_template_or_slot"}
    if target.get("world") != "persistent" or target.get("quality") != "legendary":
        metadata["status"] = "unsupported_world_or_quality"
        return resolved, metadata
    profile = _profile_for(target)
    if profile is None:
        return resolved, metadata
    metadata.update(profile_id=profile.profile_id, template=profile.template, slot=profile.slot,
                    source_kind="saved_game_previews", fee_model="half_up_mean_times_template_rate")
    stats = target.get("stats")
    if not isinstance(stats, dict) or not stats:
        metadata["status"] = "incomplete_stat_schema"
        return resolved, metadata
    names = set(stats)
    expected = profile.fixed_stats | PRIMARY_ATTRIBUTES | PHYSICAL_MITIGATIONS
    if (names - expected or not profile.fixed_stats <= names
            or len(names & PRIMARY_ATTRIBUTES) != profile.primary_count
            or len(names & PHYSICAL_MITIGATIONS) != profile.mitigation_count):
        metadata["status"] = "incomplete_or_unobserved_stat_schema"
        return resolved, metadata
    if any(type(roll) is not int or not 170 <= roll <= 200 for roll in stats.values()):
        metadata["status"] = "unsupported_stat_rolls"
        return resolved, metadata
    bindings = recipe.get("bindings", {})
    if not isinstance(bindings, dict):
        raise ValueError("Binding mapping must be an object")
    resolved["bindings"] = {stat: BINDINGS[stat] for stat in stats}
    resolved["bindings"].update(bindings)
    if resolved.get("core_id") is None:
        resolved["core_id"] = profile.core_id
    if resolved.get("cores_per_charged_stat") is None and profile.cores_per_charged_stat is not None:
        resolved["cores_per_charged_stat"] = profile.cores_per_charged_stat
    total, count = sum(stats.values()), len(stats)
    mean_rounded = (2 * total + count) // (2 * count)
    resolved["profile_fee_C"] = mean_rounded * profile.fee_multiplier_C
    overrides = []
    if resolved.get("core_id") != profile.core_id:
        overrides.append("core_id")
    if resolved.get("cores_per_charged_stat") != profile.cores_per_charged_stat:
        overrides.append("cores_per_charged_stat")
    if any(material != BINDINGS.get(stat) for stat, material in bindings.items()):
        overrides.append("bindings")
    if recipe.get("fixed_fee_C") is not None:
        overrides.append("fixed_fee_C")
    metadata.update(status="resolved", stat_schema="validated_template_schema",
                    fee_multiplier_C=profile.fee_multiplier_C, rounded_mean=mean_rounded,
                    core_quantity_verified=profile.cores_per_charged_stat is not None,
                    scenario_overrides=overrides)
    return resolved, metadata
