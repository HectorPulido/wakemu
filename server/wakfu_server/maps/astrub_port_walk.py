"""Settle the native Astrub Port objective after a committed public walk."""

from wakfu_server.achievements import mission_toolkit, storage

MAP = 527
QUEST = 1676
AUDIENCE = 3103
OBJECTIVE = 9406

# The installed marker (95, 5, 6) is occupied. The connected cells
# immediately north, west and south are on the same port deck.
APPROACH = frozenset({(95, 4, 6), (94, 5, 6), (95, 6, 6)})


def entered_port(path):
    return any(
        source not in APPROACH and target in APPROACH
        for source, target in zip(path, path[1:])
    )


def settle(store, account_id, generation, owner, endpoint):
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, owner, selected=True)
        actual = store.character(account_id, owner, db)
        if (actual["map_id"], actual["instance_id"]) != (MAP, 0) or tuple(
            actual[axis] for axis in "xyz"
        ) != endpoint:
            return []
        state = storage.load_locked(db, owner)
        if (
            actual["level"] < 25
            or QUEST not in state["running"]
            or AUDIENCE not in state["objectives"]
            or OBJECTIVE in state["objectives"]
        ):
            return []
        from wakfu_server.simple_item_actions import _idle

        _idle(db, owner, store.now())
        return mission_toolkit.settle(
            db,
            store,
            actual,
            token="astrub-port-walk:9406",
            kind="world_walk_checkpoint",
            reference=OBJECTIVE,
        )


def handle(session, scene_path):
    state, runtime = session.state, session.runtime
    if state.character["instance_id"] or session.environment_blocked():
        return
    path = [tuple(cell[axis] for axis in "xyz") for cell in scene_path]
    if not entered_port(path):
        return
    owner = state.character["id"]
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id, generation=state.generation, character_id=owner
        )
        packets = settle(
            runtime.STORE, state.account_id, state.generation, owner, path[-1]
        )
    if packets:
        session.publish_settled_quest_packets(packets)
