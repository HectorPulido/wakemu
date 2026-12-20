"""Scoped operator adjustments for the currently selected PvE fight.

These helpers only prepare a cloned terminal-independent fight transition.  They
do not dispatch damage, death callbacks, loot, or mission settlement.  The
ordinary combat publication path remains responsible for broadcasting the
resulting fight events to participants.
"""

from copy import deepcopy

from .combat_shared import Transition

_ELEMENT_RESISTANCE_STATS = {
    "fire": 28,
    "earth": 29,
    "water": 30,
    "air": 31,
}
_ELEMENT_MASTERY_STATS = {"fire": 21, "earth": 22, "water": 23, "air": 24}
_SIGNED_MIN = -(1 << 31)
_SIGNED_MAX = (1 << 31) - 1
# Native damage exponentiates resistance. Keep operator reductions within
# normal arithmetic range even when the characteristic's native floor is i32.
_OPERATOR_RESISTANCE_FLOOR = -1000


def _selected_actor(fight, *, account_id, character_id):
    if getattr(fight, "phase", None) == "placement":
        raise ValueError("Wait for the first turn before adjusting monsters")
    if fight is None or getattr(fight, "phase", None) != "active":
        raise ValueError("The combat is no longer active")
    actor = getattr(fight, "actors", {}).get(character_id)
    if (
        actor is None
        or not getattr(actor, "controlled", False)
        or getattr(actor, "owner_id", None) != account_id
        or getattr(actor, "pve_withdrawn", False)
    ):
        raise ValueError("The character does not own an active PvE combat actor")
    return actor


def _clone(fight, runtime):
    if runtime is None:
        from .combat_abandon import placement_runtime

        runtime = placement_runtime(fight, None)
    return deepcopy((fight, runtime))


def _enemy_npcs(fight, selected):
    if getattr(fight, "is_duel", False) or any(
        getattr(actor, "controlled", False)
        and actor.team != selected.team
        and not getattr(actor, "pve_withdrawn", False)
        for actor in fight.actors.values()
    ):
        raise ValueError("The adjustment is only available in PvE combat")
    return tuple(
        actor
        for actor in fight.actors.values()
        if actor.team != selected.team
        and type(getattr(actor, "id", None)) is int
        and actor.id < 0
        and not getattr(actor, "controlled", False)
        and not getattr(actor, "pve_withdrawn", False)
        and getattr(actor, "native_summon_source", None) is None
        and getattr(actor, "hp", 0) > 0
    )


def _hostile_npc_summon(fight, selected, actor):
    from .combat_controller_registry import current_native_controller
    from .combat_effective_control import effective_affiliation

    if (
        actor is None
        or actor.team == selected.team
        or getattr(actor, "pve_withdrawn", False)
        or actor.hp <= 0
        or not isinstance(getattr(actor, "native_summon_source", None), dict)
        or effective_affiliation(fight, actor) != actor.team
        or effective_affiliation(fight, selected) == actor.team
    ):
        return False
    records = getattr(fight, "native_summon_registrations", {})
    seen = set()
    creator = actor
    while creator is not None and creator.id not in seen:
        if (
            creator.controlled
            or creator.owner_id is not None
            or creator.team != actor.team
        ):
            return False
        source = getattr(creator, "native_summon_source", None)
        if source is None:
            return creator.id not in records
        row = records.get(creator.id)
        authority = row.get("authority") if isinstance(row, dict) else None
        if (
            not isinstance(source, dict)
            or not isinstance(authority, dict)
            or (creator is actor and row.get("retired", False))
            or row.get("actor_id") != creator.id
            or source.get("native_relation_source")
            != "big.new_bje.fdt_initial_registration"
            or authority.get("is_summon") is not True
            or authority.get("is_player") is not False
            or type(source.get("ref")) is not int
            or type(source.get("level")) is not int
            or authority.get("breed_id") != source.get("ref")
            or authority.get("native_real_level") != source.get("level")
            or type(row.get("caster_id")) is not int
            or type(row.get("controller_id")) is not int
            or row.get("caster_id") != source.get("caster_id")
            or row.get("controller_id") != source.get("controller_id")
        ):
            return False
        controller_id = row["controller_id"]
        if creator is actor and hasattr(fight, "native_controller_registry"):
            controller_id = current_native_controller(fight, creator.id)
        controller = fight.actors.get(controller_id)
        if (
            controller is None
            or controller.controlled
            or controller.owner_id is not None
            or controller.team != actor.team
        ):
            return False
        seen.add(creator.id)
        creator = fight.actors.get(row["caster_id"])
    return False


def _operator_targets(fight, selected, target):
    enemies = _enemy_npcs(fight, selected)
    if target == "all":
        return enemies
    if type(target) is not int:
        raise ValueError("Monster target must be an actor ID or all")
    actor = fight.actors.get(target)
    if any(enemy.id == target for enemy in enemies) or _hostile_npc_summon(
        fight, selected, actor
    ):
        return (actor,)
    return ()


def inspect_monsters(fight, *, account_id, character_id):
    selected = _selected_actor(fight, account_id=account_id, character_id=character_id)
    enemies = _enemy_npcs(fight, selected)
    summons = tuple(
        actor
        for actor in fight.actors.values()
        if _hostile_npc_summon(fight, selected, actor)
    )
    return enemies + summons


def _packets(candidate, runtime, actor_ids):
    from .combat_wire import actor_state

    serializer = getattr(runtime, "runtime_stats_serializer", None)
    simple_serializer = getattr(runtime, "stats_serializer", None)
    if not callable(serializer) and not callable(simple_serializer):
        raise ValueError("Combat runtime has no native actor-stat serializer")
    packets = []
    for actor_id in actor_ids:
        actor = candidate.actors[actor_id]
        stats = (
            serializer(actor, candidate)
            if callable(serializer)
            else simple_serializer(actor)
        )
        packets.append((12873, actor_state(12873, candidate.id, actor_id, stats)))
    return tuple(packets)


def _transition(
    candidate,
    candidate_runtime,
    *,
    operation,
    account_id,
    character_id,
    changes,
    changed_actor_ids,
):
    candidate._event(
        "administrative_adjustment",
        command=operation,
        account_id=account_id,
        character_id=character_id,
        changes=tuple(changes),
    )
    packets = _packets(candidate, candidate_runtime, changed_actor_ids)
    candidate_runtime.fight = candidate
    return Transition(candidate, candidate_runtime, packets)


def lower_monster_hp(
    fight, runtime, *, account_id, character_id, percentage, target="all"
):
    """Lower selected living enemies to at most ``percentage`` of max HP.

    Current HP is never increased.  A target remains alive at a minimum of one
    HP; no death event or death callback is synthesized by this command.
    """
    from .combat_hp_raw import hp_raw_present, set_hp_raw_current

    _selected_actor(fight, account_id=account_id, character_id=character_id)
    if type(percentage) is not int or not 1 <= percentage <= 100:
        raise ValueError("HP percentage must be an integer from 1 to 100")
    changes = []
    candidate, candidate_runtime = _clone(fight, runtime)
    enemies = _operator_targets(candidate, candidate.actors[character_id], target)
    if not enemies:
        raise ValueError("No living enemy monster matches the target")
    for actor in enemies:
        maximum = getattr(actor, "max_hp", None)
        if type(maximum) is not int or not 0 < maximum <= _SIGNED_MAX:
            raise ValueError("Enemy NPC has no authoritative maximum HP")
        minimum = (getattr(actor, "effect_minima", None) or {}).get(1, 0)
        target = max(1, minimum, (maximum * percentage) // 100)
        before = actor.hp
        after = min(before, target)
        if after == before:
            continue
        if hp_raw_present(actor):
            set_hp_raw_current(actor, after)
            after = actor.hp
        else:
            actor.hp = after
            if isinstance(getattr(actor, "effect_stats", None), dict):
                actor.effect_stats[1] = after
        if after == before:
            continue
        candidate._event(
            "characteristic_changed",
            source_id=character_id,
            target_id=actor.id,
            stat_id=1,
            actual=before - after,
            current=after,
        )
        changes.append(
            {"actor_id": actor.id, "stat_id": 1, "before": before, "after": after}
        )
    if not changes:
        return Transition(fight, runtime, ())
    return _transition(
        candidate,
        candidate_runtime,
        operation="!mobhp",
        account_id=account_id,
        character_id=character_id,
        changes=changes,
        changed_actor_ids=tuple(row["actor_id"] for row in changes),
    )


def weaken_monster(
    fight,
    runtime,
    *,
    account_id,
    character_id,
    target,
    element,
    points,
):
    """Subtract resistance from enemy NPCs or one explicit registered summon."""
    if type(points) is not int or points <= 0:
        raise ValueError("Resistance points must be positive")
    return _adjust_elemental_monsters(
        fight,
        runtime,
        account_id=account_id,
        character_id=character_id,
        target=target,
        element=element,
        stat_ids=_ELEMENT_RESISTANCE_STATS,
        operation="!mobweak",
        reduced_value=lambda before: max(_OPERATOR_RESISTANCE_FLOOR, before - points),
    )


def cap_monster_mastery(
    fight, runtime, *, account_id, character_id, target, element, maximum
):
    """Cap elemental mastery in an operator's current PvE fight."""
    if type(maximum) is not int or not 0 <= maximum <= _SIGNED_MAX:
        raise ValueError("Mastery cap must be a nonnegative signed integer")
    return _adjust_elemental_monsters(
        fight,
        runtime,
        account_id=account_id,
        character_id=character_id,
        target=target,
        element=element,
        stat_ids=_ELEMENT_MASTERY_STATS,
        operation="!mobpower",
        reduced_value=lambda _before: maximum,
    )


def _adjust_elemental_monsters(
    fight,
    runtime,
    *,
    account_id,
    character_id,
    target,
    element,
    stat_ids,
    operation,
    reduced_value,
):
    from .combat_copied_pa import set_copied_current

    _selected_actor(fight, account_id=account_id, character_id=character_id)
    if not isinstance(element, str):
        raise ValueError("Element must be fire, earth, water, air or all")
    element = element.lower()
    stats = tuple(stat_ids) if element == "all" else (element,)
    if any(name not in stat_ids for name in stats):
        raise ValueError("Unknown element")
    candidate, candidate_runtime = _clone(fight, runtime)
    selected = candidate.actors[character_id]
    enemies = _operator_targets(candidate, selected, target)
    if not enemies:
        raise ValueError("No living enemy monster matches the target")
    changes = []
    for actor in enemies:
        values = getattr(actor, "effect_stats", None)
        if not isinstance(values, dict):
            raise ValueError("Enemy NPC has no authoritative elemental characteristics")
        for name in stats:
            stat_id = stat_ids[name]
            if stat_id not in values:
                raise ValueError(
                    "Enemy NPC lacks the requested elemental characteristic"
                )
            before = values[stat_id]
            if type(before) is not int or not _SIGNED_MIN <= before <= _SIGNED_MAX:
                raise ValueError(
                    "Enemy NPC characteristic is outside native signed range"
                )
            minimum = (getattr(actor, "effect_minima", None) or {}).get(
                stat_id, _SIGNED_MIN
            )
            after = min(before, max(minimum, reduced_value(before)))
            if getattr(actor, "native_copy_pa_source", None) is not None:
                set_copied_current(candidate, actor, stat_id, after)
                after = values[stat_id]
            else:
                values[stat_id] = after
            if before == after:
                continue
            candidate._event(
                "characteristic_changed",
                source_id=character_id,
                target_id=actor.id,
                stat_id=stat_id,
                actual=before - after,
                current=after,
            )
            changes.append(
                {
                    "actor_id": actor.id,
                    "stat_id": stat_id,
                    "element": name,
                    "before": before,
                    "after": after,
                }
            )
    if not changes:
        return Transition(fight, runtime, ())
    return _transition(
        candidate,
        candidate_runtime,
        operation=operation,
        account_id=account_id,
        character_id=character_id,
        changes=changes,
        changed_actor_ids=tuple(dict.fromkeys(row["actor_id"] for row in changes)),
    )
