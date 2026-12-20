"""Competitive build projection from an owned matching sheet or local fallback.

Owned build metadata, equipment and selection remain durable and unmodified.
The automatic formula is configurable server policy.
"""

from wakfu_server.character_levels import MAX_CHARACTER_LEVEL

NATIVE_BANDS = (20, 35, 50, 65, 80, 95, 110, 125, 140, 155, 170, 185, 200, 215, 230)
COMPETITIVE_CAPS = (*NATIVE_BANDS, MAX_CHARACTER_LEVEL)


def load_context(db, character):
    """Read difficulty from current durable membership, never from UI requests.

    This intentionally does not invoke selection(): its write/lock path calls
    Store.character and would recurse if used during character hydration.
    """
    if character.get("instance_id", 0) == 0:
        return None
    row = db.execute(
        "SELECT i.instance_id,d.competitive,d.competitive_max_level,d.revision "
        "FROM dungeon_instances i "
        "JOIN dungeon_instance_members m ON m.instance_id=i.instance_id "
        "LEFT JOIN dungeon_difficulty_selections d ON d.instance_id=i.instance_id "
        "WHERE i.instance_id=%s AND m.character_id=%s "
        "AND i.status IN ('active','completed') AND m.status='active'",
        (character["instance_id"], character["id"]),
    ).fetchone()
    if row is None:
        return None
    if row["competitive"] is None:
        # Legacy runs can precede difficulty selection. Do not invent a cap or
        # write configuration from a read-only character hydration path.
        return None
    if type(row["competitive"]) is not bool:
        raise ValueError("Invalid authoritative competitive selection")
    cap = row["competitive_max_level"]
    revision = row["revision"]
    if type(revision) is not int or revision < 0:
        raise ValueError("Invalid dungeon modulation selection revision")
    if row["competitive"]:
        if type(cap) is not int or cap not in COMPETITIVE_CAPS:
            raise ValueError("Invalid native competitive level band")
    elif cap != 0 or type(cap) is not int:
        raise ValueError("Ordinary dungeon cannot impose a competitive level band")
    return dict(
        instance_id=row["instance_id"],
        selection_revision=revision,
        competitive=row["competitive"],
        maximum_level=cap,
    )


def capped_level(owned_level, context):
    """Compute only the bound; callers still need a complete native projection."""
    if type(owned_level) is not int or not 1 <= owned_level <= MAX_CHARACTER_LEVEL:
        raise ValueError("Invalid owned character/build level")
    if context is None or not context["competitive"]:
        return owned_level
    cap = context["maximum_level"]
    if type(cap) is not int or cap not in COMPETITIVE_CAPS:
        raise ValueError("Invalid native competitive level band")
    return min(owned_level, cap)


POLICY_NAME = "dungeon_automatic_modulation_policy"
DEFAULT_POLICY = dict(
    version=1,
    hp_per_level=10,
    mastery_per_level=4,
    resistance_divisor=2,
    critical_divisor=10,
    initiative_per_level=1,
    ap_thresholds=[50, 125],
    mp_thresholds=[80],
)


def validate_policy(policy):
    """Reject malformed configuration rather than silently changing balance."""
    if not isinstance(policy, dict) or set(policy) != set(DEFAULT_POLICY):
        raise ValueError("Invalid automatic modulation policy fields")
    if type(policy["version"]) is not int or policy["version"] != 1:
        raise ValueError("Unsupported automatic modulation policy version")
    for key, lower, upper in (
        ("hp_per_level", 0, 100),
        ("mastery_per_level", 0, 50),
        ("resistance_divisor", 1, 200),
        ("critical_divisor", 2, 200),
        ("initiative_per_level", 0, 10),
    ):
        if type(policy[key]) is not int or not lower <= policy[key] <= upper:
            raise ValueError("Invalid automatic modulation coefficient")
    for key, limit in (("ap_thresholds", 6), ("mp_thresholds", 3)):
        thresholds = policy[key]
        if (
            not isinstance(thresholds, list)
            or len(thresholds) > limit
            or any(
                type(level) is not int or not 1 <= level <= MAX_CHARACTER_LEVEL
                for level in thresholds
            )
            or thresholds != sorted(set(thresholds))
        ):
            raise ValueError("Invalid automatic modulation resource thresholds")
    return dict(
        policy,
        ap_thresholds=list(policy["ap_thresholds"]),
        mp_thresholds=list(policy["mp_thresholds"]),
    )


def profile_stats(level, policy):
    """Add the same explicit flat profile to native world and combat stats."""
    if type(level) is not int or not 1 <= level <= MAX_CHARACTER_LEVEL:
        raise ValueError("Invalid automatic modulation level")
    policy = validate_policy(policy)
    stats = {
        1: level * policy["hp_per_level"],
        2: sum(level >= threshold for threshold in policy["ap_thresholds"]),
        3: sum(level >= threshold for threshold in policy["mp_thresholds"]),
        9: min(100, level // policy["critical_divisor"]),
        35: level * policy["initiative_per_level"],
    }
    stats.update(
        {identity: level * policy["mastery_per_level"] for identity in (21, 22, 23, 24)}
    )
    stats.update(
        {
            identity: level // policy["resistance_divisor"]
            for identity in (28, 29, 30, 31)
        }
    )
    return stats


def projected_deck(character, source, level):
    """Retain legal owned spell choices and slot positions without changing XP."""
    from wakfu_server.spells import (
        ACTIVE_SLOT_LEVELS,
        PASSIVE_SLOT_LEVELS,
        available_spells,
        default_deck,
        encode_deck,
        validate_deck,
    )

    source_level = character.get("effective_level", character["level"])
    decoded = validate_deck(
        source or default_deck(character),
        character["breed"],
        source_level,
        character=character,
    )
    available = {
        spell["id"]: spell
        for spell in available_spells(character["breed"], level, character=character)
    }
    slots = {}
    for key, thresholds in (
        ("active", ACTIVE_SLOT_LEVELS),
        ("passive", PASSIVE_SLOT_LEVELS),
    ):
        slots[key] = [
            (
                spell
                if spell in available
                and available[spell]["kind"] == key
                and level >= thresholds[index]
                else 0
            )
            for index, spell in enumerate(decoded[key])
        ]
    result = encode_deck(slots["active"], slots["passive"], level)
    validate_deck(result, character["breed"], level, character=character)
    return result


def _valid_owned_build(character, index, source, *, require_equipment=False):
    from wakfu_server.builds import KEYS, validate
    from wakfu_server.wire import proto_fields

    try:
        if index == 0 and index not in character.get("builds", {}):
            return not require_equipment
        blobs = {key: bytes.fromhex(source.get(key, "")) for key in KEYS}
        if require_equipment and not any(
            tag == 10 for tag, _ in proto_fields(blobs["equipment"])
        ):
            return False
        # Missing optional sections use the same defaults as the owned registry.
        validate(character, index, blobs, retained_aptitude_sheet=source.get("sheet"))
    except (ValueError, TypeError):
        return False
    return True


def _equipment_at_cap(character, source, owned_level, level):
    """Keep the original UIDs and slots that qualify for the lower actor level."""
    from wakfu_server.equipment import RULES, physical_sheet
    from wakfu_server.wire import proto_field

    actor = dict(character, level=owned_level, effective_level=owned_level)
    physical = physical_sheet(actor, bytes.fromhex(source.get("equipment", "")))
    owned = {item["uid"]: item for item in character.get("inventory_items", ())}
    return b"".join(
        proto_field(10, proto_field(8, entry["uid"]) + proto_field(16, entry["slot"]))
        for entry in physical
        if RULES[owned[entry["uid"]]["reference"]]["minimum_level"] <= level
    )


def _aptitudes_at_cap(character, source, level):
    """Scale only over-budget categories on the temporary equipped sheet."""
    from wakfu_server.aptitudes import (
        BONUS_CATEGORY,
        budgets,
        validate,
        validate_owned_sheet,
    )
    from wakfu_server.wire import proto_field, proto_fields

    cap = proto_field(24, level)
    try:
        blob = bytes.fromhex(source.get("aptitudes", ""))
        if not blob:
            return cap
        owned = validate_owned_sheet(character, blob)
    except (TypeError, ValueError):
        # Invalid source data cannot acquire legitimacy by being scaled down.
        return cap

    available = budgets(level)
    points = owned["allocations"].copy()
    for category, spent in owned["spent"].items():
        limit = available[category]
        if spent <= limit:
            continue
        # Largest remainder with integer arithmetic. Original wire ordering
        # cannot break a tie or transfer unused points between categories.
        remaining = limit
        remainders = []
        for bonus, count in owned["allocations"].items():
            if BONUS_CATEGORY[bonus] != category:
                continue
            points[bonus], remainder = divmod(count * limit, spent)
            remaining -= points[bonus]
            if remainder:
                remainders.append((-remainder, bonus))
        for _, bonus in sorted(remainders)[:remaining]:
            points[bonus] += 1

    if points == owned["allocations"]:
        projected = cap + b"".join(
            proto_field(tag, value) for tag, value in proto_fields(blob) if tag != 24
        )
    else:
        projected = cap + b"".join(
            proto_field(34, proto_field(8, bonus) + proto_field(16, count))
            for bonus, count in points.items()
        )
    validate(dict(character, level=level), projected)
    return projected


def project(character, context, policy):
    """Select the owned build or project its eligible equipment at the dungeon cap."""
    if context is None or not context["competitive"]:
        return character
    if "dungeon_modulation" in character:
        raise ValueError("Dungeon modulation cannot be projected twice")
    from wakfu_server.builds import effective_sheet_level, catalog_indices
    from wakfu_server.wire import proto_field, proto_fields

    policy = validate_policy(policy)
    owned_index = character.get("active_build_index", 0)
    owned_builds = character.get("builds", {})
    source = owned_builds.get(owned_index, {})
    try:
        owned_level = effective_sheet_level(character, owned_index)
    except ValueError:
        owned_level = character["level"]
        source = {}
    level = capped_level(character["level"], context)
    result = dict(character, builds=dict(owned_builds), effective_level=level)
    modulation = dict(
        context,
        policy_version=policy["version"],
        build_index=owned_index,
        owned_active_build_index=owned_index,
        owned_effective_level=owned_level,
        effective_level=level,
        stats={},
        automatic=False,
        projected_equipment=False,
    )
    result["dungeon_modulation"] = modulation
    equipment = b""
    if owned_level > level:
        equipment = _equipment_at_cap(character, source, owned_level, level)
    selected = None
    if owned_level <= level and _valid_owned_build(character, owned_index, source):
        selected = owned_index, owned_level
    elif not equipment:
        # Prefer the highest eligible equipped sheet; sorted indices break ties.
        for candidate in sorted(owned_builds):
            if candidate == owned_index:
                continue
            try:
                candidate_level = effective_sheet_level(character, candidate)
            except ValueError:
                continue
            if candidate_level > level or (
                selected is not None and candidate_level <= selected[1]
            ):
                continue
            if _valid_owned_build(
                character, candidate, owned_builds[candidate], require_equipment=True
            ):
                selected = candidate, candidate_level
    if selected is not None:
        index, effective = selected
        result.update(active_build_index=index, effective_level=effective)
        modulation.update(build_index=index, effective_level=effective)
        return result

    original = dict(character, effective_level=owned_level)
    try:
        deck = projected_deck(original, bytes.fromhex(source.get("deck", "")), level)
    except (ValueError, TypeError):
        # A legacy deck may be stale even when its equipment is usable.
        deck = projected_deck(original, b"", level)
    occupied = set(catalog_indices(character))
    index = next(
        (candidate for candidate in range(127, 0, -1) if candidate not in occupied),
        None,
    )
    if index is None:
        raise ValueError("No free native automatic build slot")
    owned_sheet = dict(proto_fields(bytes.fromhex(source.get("sheet", ""))))
    sheet = b"".join(
        proto_field(tag, value)
        for tag, value in (
            (8, index),
            (18, owned_sheet.get(18, b"") if equipment else b""),
            (24, level),
            (56, 0),
            (64, 1),
        )
    )
    result["builds"][index] = dict(
        sheet=sheet.hex(),
        equipment=(equipment + proto_field(424, level)).hex(),
        deck=deck.hex(),
        aptitudes=(
            _aptitudes_at_cap(character, source, level)
            if equipment
            else proto_field(24, level)
        ).hex(),
    )
    result["active_build_index"] = index
    modulation.update(
        build_index=index,
        stats={} if equipment else profile_stats(level, policy),
        automatic=True,
        projected_equipment=bool(equipment),
    )
    return result


def hydrate(db, character):
    """Attach only a server-derived profile; lifecycle callers reconcile HP."""
    context = load_context(db, character)
    if context is None or not context["competitive"]:
        return character
    row = db.execute(
        "SELECT value FROM settings WHERE name=%s", (POLICY_NAME,)
    ).fetchone()
    if row is None:
        raise ValueError("Missing automatic dungeon modulation policy")
    result = project(character, context, row["value"])
    from wakfu_server.health_policy import visible

    # A legitimate equipment zero belongs to its previous maximum. Derive
    # the new maximum first, then apply the same wound rule as reconfigure.
    if result.get("hp_zero_valid", False):
        maximum = effective_health_max(dict(result, hp_zero_valid=False))
        result["hp_zero_valid"] = result["hp_damage"] >= maximum
    else:
        maximum = effective_health_max(result)
    result["max_hp"] = maximum
    result["hp"] = visible(
        maximum,
        result["hp_damage"],
        result["health_dead"],
        result.get("hp_zero_valid", False),
    )
    return result


def bonus_stats(character, index):
    """Expose profile bonuses only for its trusted temporary selected sheet."""
    context = character.get("dungeon_modulation")
    if context is None or index != context["build_index"]:
        return {}
    return dict(context["stats"])


def effective_health_max(character):
    """Use the normal reducer for the temporary or restored owned profile."""
    from wakfu_server.equipment_stats import effective_character

    return effective_character(character)["max_hp"]
