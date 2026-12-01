"""Authorize the Hall of Wagnar's installed public antechamber passage."""

import struct
from uuid import uuid4

HALL = 1232
DOOR = 30698
PASSAGE_EFFECT = 3133
APPROACH = (-3, -1, 0)
DESTINATION = dict(map_id=1233, instance_id=0, x=6, y=0, z=0, direction=5)


def request(character, body):
    return (
        character.get("instance_id", 0) == 0
        and character["map_id"] == HALL
        and len(body) == 12
        and struct.unpack(">qHH", body) == (DOOR, 0, 0)
    )


def transit(store, account_id, generation, character, body, *, loaded, blocked):
    from wakfu_server import mission_transport, world_static
    from wakfu_server.achievements import mission_toolkit, storage
    from wakfu_server.dungeon_achievement_authority import queries_from_state
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    if not loaded or blocked or not request(character, body):
        raise ValueError("The Evil Door requires a loaded idle owner")
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, character)
        actual = store.character(account_id, character["id"], db)
        if not request(actual, body):
            raise ValueError("The Evil Door is outside the current scene")
        journal = queries_from_state(storage.load_locked(db, actual["id"]))
        if not (
            journal["IsAchievementRunning"](4273)
            or journal["IsAchievementComplete"](4273)
        ):
            # The earlier inspection is settled by the configured public object.
            return None
        _idle(db, actual["id"], store.now())
        if tuple(actual[key] for key in ("x", "y", "z")) != APPROACH:
            raise ValueError("Approach the Evil Door before using it")
        source = world_static.interaction(actual, body)
        if source["type"] != "GenericActivableInteractiveElement" or (
            source["x"],
            source["y"],
            source["z"],
        ) != (-3, -1, 0):
            raise ValueError("The Evil Door differs from its installed source")
        saved, packets = mission_transport.public_transition_locked(
            db, store, account_id, generation, actual, DESTINATION
        )
        packets.extend(
            mission_toolkit.settle(
                db,
                store,
                saved,
                token=f"forfut-evil-door:{uuid4().hex}",
                kind="transport_entered",
                reference=PASSAGE_EFFECT,
            )
        )
        return store.character(account_id, saved["id"], db), packets


def handle(app):
    state, runtime = app.state, app.runtime
    if not request(state.character, state.body):
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        result = transit(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            state.body,
            loaded=state.loaded,
            blocked=app.environment_blocked() or state.environment_ticket is not None,
        )
    if result is None:
        return False
    saved, packets = result
    app.publish_public_transport(
        {"direction": saved["direction"]}, saved, generic_route=True
    )
    app.publish_settled_quest_packets(packets)
    return True
