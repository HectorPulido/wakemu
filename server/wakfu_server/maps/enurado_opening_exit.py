"""Local return from the completed Enurado prologue to Pandora's house."""

APPROACH = (-4, 0, 0)
DESTINATION = dict(map_id=838, instance_id=0, x=0, y=-1, z=0, direction=3)


def at_exit(character):
    return (
        character["map_id"] == 840
        and character.get("instance_id", 0) == 0
        and tuple(character[axis] for axis in "xyz") == APPROACH
    )


def settle(store, account_id, generation, owner):
    from wakfu_server import mission_transport
    from wakfu_server.achievements import storage
    from wakfu_server.simple_item_actions import _idle

    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, owner, selected=True)
        actual = store.character(account_id, owner, db)
        if not at_exit(actual):
            return None
        journal = storage.load_locked(db, owner)
        if 3965 not in journal["objectives"] or not (
            1954 in journal["running"] or 1954 in journal["completed"]
        ):
            return None
        _idle(db, owner, store.now())
        return mission_transport.public_transition_locked(
            db, store, account_id, generation, actual, dict(DESTINATION)
        )


def handle(session, scene_path):
    state, runtime = session.state, session.runtime
    if (
        state.character["map_id"] != 840
        or state.character.get("instance_id", 0)
        or not state.loaded
        or session.environment_blocked()
        or state.environment_ticket is not None
        or len(scene_path) < 2
        or tuple(scene_path[-1][axis] for axis in "xyz") != APPROACH
    ):
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        result = settle(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character["id"],
        )
    if result is None:
        return False
    saved, packets = result
    session.publish_public_transport(
        {"direction": saved["direction"]}, saved, generic_route=True
    )
    if packets:
        session.publish_settled_quest_packets(packets)
    return True
