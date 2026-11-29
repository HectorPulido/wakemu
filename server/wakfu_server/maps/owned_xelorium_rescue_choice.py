"""Select an exclusive Xelorium rescue through its existing owned actors."""

from wakfu_server.achievements import mission_toolkit

CONTROLLER = "xelorium-present-rescue-935"
MAP_ID = 935
PREDECESSOR = 2428
ARRIVAL_OBJECTIVE = 4820
CHOICES = {2429: (3404, 662), 2430: (3403, 661)}
OBJECTIVES = {2429: 4821, 2430: 4822}


def pending(state):
    assigned = set(state["running"]) | set(state["completed"])
    return (
        PREDECESSOR in state["running"]
        and PREDECESSOR not in state["completed"]
        and ARRIVAL_OBJECTIVE not in state["objectives"]
        and CHOICES.keys().isdisjoint(assigned)
    )


def is_room(profile):
    return profile["map_id"] == MAP_ID and (
        profile.get("controller_id", profile["id"]) == CONTROLLER
    )


def offers(profile, state):
    return is_room(profile) and profile["quest_id"] in CHOICES and pending(state)


def arrival_hint(selected, variant, state):
    if not (
        is_room(selected)
        and variant == {"quest_id": PREDECESSOR, "objective_id": ARRIVAL_OBJECTIVE}
        and pending(state)
    ):
        return None
    from wakfu_server.ecology_feedback import information

    return information(
        "Choose whom to rescue. Approach Pandora or Chad and interact with them."
    )


def settle(db, store, character, profile, row, state, *, action_id):
    """Run after authenticated owner and approach checks, inside their transaction."""
    if not offers(profile, state):
        return []
    quest_id = profile["quest_id"]
    if (row["reference_id"], action_id) != CHOICES[quest_id]:
        raise ValueError("Xelorium rescue action differs from its scoped actor")
    from wakfu_server import quest_npc
    from wakfu_server.achievements import owned_quest_encounters, storage

    definition = mission_toolkit.definitions(
        db, {"activations": [{"quest_id": quest_id}]}
    )[quest_id]
    instance_id = character["instance_id"]
    route = db.execute(
        "SELECT context_route_key FROM dungeon_instances WHERE instance_id=%s",
        (instance_id,),
    ).fetchone()
    if route is None:
        raise ValueError("Xelorium rescue lost its qualified entry")
    packets = owned_quest_encounters._advance(
        db,
        store,
        character,
        {"quest_id": PREDECESSOR},
        ARRIVAL_OBJECTIVE,
        f"owned-story-entry:{instance_id}:{PREDECESSOR}",
        {"instance_id": instance_id, "route_key": route["context_route_key"]},
    )
    after_arrival = storage.load_locked(db, character["id"])
    if PREDECESSOR not in after_arrival["completed"] or not CHOICES.keys().isdisjoint(
        set(after_arrival["running"]) | set(after_arrival["completed"])
    ):
        raise ValueError("Xelorium rescue arrival or branch publication differs")
    packets.extend(quest_npc._activate(db, store, character, row, definition))
    return packets


def verify_completion(db, character, profile, outcome):
    """Keep the arrival, selected branch and scoped rescue outcome atomic."""
    from wakfu_server.achievements import storage

    quest = profile["quest_id"]
    state = storage.load_locked(db, character["id"])
    if (
        not outcome["applied"]
        or quest not in state["completed"]
        or OBJECTIVES[quest] not in state["objectives"]
    ):
        raise ValueError("Xelorium rescue branch did not complete")
