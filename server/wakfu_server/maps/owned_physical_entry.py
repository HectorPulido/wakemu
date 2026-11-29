"""Declared owned content uses persistent visits or an explicit native entry gate.

Only the installed owned-quest/story archetypes qualify. Native proximity,
entry items, effective-level policy, party and lease ownership keep their normal
producers. Source-declared strict gates evaluate the original criterion without bypasses.
Other routes retain their existing criterion callback unchanged.
"""

from contextlib import nullcontext

from wakfu_server import dungeon_instances, dungeon_entry_access

_MISSION_NAMES = (
    "IsAchievementActive",
    "IsAchievementRunning",
    "IsAchievementComplete",
    "IsAchievementObjectiveComplete",
)


def entry_policy(store, route, *, db=None):
    """Select a declared native gate or the existing persistent visit policy."""
    if not route.criterion.strip():
        return None
    with store.connection() if db is None else nullcontext(db) as db:
        row = db.execute(
            "SELECT q.configuration->'topology'->'owned_quest_encounter' AS quest_policy,"
            "q.configuration->'topology'->'owned_story_controller' AS story_policy,"
            "q.configuration->'topology'->'owned_object_trials' AS trial_policy "
            "FROM dungeon_runtime_active_configurations a JOIN dungeon_runtime_configurations q "
            "ON q.route_key=a.route_key AND q.policy_version=a.policy_version WHERE a.route_key=%s",
            (dungeon_instances.canonical_context_key(route),),
        ).fetchone()
    if row is None:
        return None
    selected = None
    if row["quest_policy"] is not None:
        from wakfu_server.achievements.owned_quest_encounters import policy

        selected = policy(
            dict(topology=dict(owned_quest_encounter=row["quest_policy"]))
        )
    elif row["story_policy"] is not None:
        from wakfu_server.owned_story_controller import policy

        selected = policy(
            dict(topology=dict(owned_story_controller=row["story_policy"]))
        )
    elif row.get("trial_policy") is not None:
        from wakfu_server import owned_object_trials

        selected = owned_object_trials.policy(
            dict(topology=dict(owned_object_trials=row["trial_policy"]))
        )
    if selected is None:
        return None
    native = selected.get("enforce_native_entry_criterion", False)
    if type(native) is not bool:
        raise ValueError("Owned native entry criterion policy must be boolean")
    if native:
        return "native"
    return (
        "persistent"
        if any(name in route.criterion for name in _MISSION_NAMES)
        else None
    )


def qualifies(store, route, *, db=None):
    return entry_policy(store, route, db=db) == "persistent"


def optional_phase_allowed(phase, authority):
    quest_id, required = phase
    objectives = (required,) if type(required) is int else required
    return authority["IsAchievementRunning"](quest_id) and all(
        authority["IsAchievementObjectiveComplete"](objective)
        for objective in objectives
    )


def _resonance_office_entry(route):
    return (
        route.key == "quest-map-1063-26832-2494"
        and route.optional_private_phase == (2771, 5581)
        and (
            route.entry_map_id,
            route.entry_object_id,
            route.destination_id,
            route.start_map_id,
        )
        == (1137, 26832, 2494, 1063)
    )


def _private_phase_allowed(route, authority):
    if optional_phase_allowed(route.optional_private_phase, authority):
        return True
    # The installed factory airlock 26780/action0 already accepts this phase
    # and signs the native return to the public Charles-Henri office.
    return _resonance_office_entry(route) and optional_phase_allowed(
        (4702, 9764), authority
    )


def offers_private_entry(store, character, route):
    if route.key == "quest-map-1299-16254-938" and (
        route.entry_map_id,
        route.entry_object_id,
        route.destination_id,
        route.start_map_id,
    ) == (1295, 16254, 938, 1299):
        from wakfu_server.achievements import whisper_melody

        with store.connection() as db:
            if whisper_melody.offers_public_audience(db, character):
                return False
    if route.optional_private_phase is None:
        return True
    from wakfu_server.dungeon_achievement_authority import queries

    return _private_phase_allowed(route, queries(store, character["id"]))


def allowed(store, character, route, *, enforce_native_entry_criterion=False):
    """Authorize a declared visit or native gate without rewriting its criterion."""
    if type(enforce_native_entry_criterion) is not bool:
        raise ValueError("Owned native entry criterion policy must be boolean")
    if enforce_native_entry_criterion:
        from wakfu_server import dungeon_achievement_authority, dungeon_criteria

        authority = dungeon_achievement_authority.queries(store, character["id"])
        if "IsHero" in route.criterion:
            from wakfu_server.achievements.source_quest_encounters import _hero

            def is_hero():
                with store.connection() as db:
                    return _hero(db, character)

            authority["IsHero"] = is_hero
        if _resonance_office_entry(route) and not _private_phase_allowed(
            route, authority
        ):
            return False
        return dungeon_criteria.evaluate(
            store,
            route.criterion,
            character=character,
            queries=authority,
        )
    return dungeon_entry_access.evaluate_owned_visit(
        store,
        route.criterion,
        character=character,
        destination_map_id=route.start_map_id,
    )
