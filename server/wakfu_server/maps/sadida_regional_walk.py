"""Credit the Sadida trail only after an authenticated committed walk."""

from uuid import uuid4

from wakfu_server.achievements import mission_toolkit, storage

MAP = 1264
QUEST = 4722
TRAIL = (99, 1, 0)


def ending(path):
    if len(path) > 1 and any(
        source != TRAIL and target == TRAIL for source, target in zip(path, path[1:])
    ):
        return path[-1]
    return None


def settle(store, account_id, generation, owner, endpoint):
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, owner, selected=True)
        actual = store.character(account_id, owner, db)
        if (actual["map_id"], actual["instance_id"]) != (MAP, 0) or tuple(
            actual[k] for k in "xyz"
        ) != endpoint:
            return []
        state = storage.load_locked(db, owner)
        if (
            QUEST not in state["running"]
            or 9815 not in state["objectives"]
            or 9816 in state["objectives"]
        ):
            return []
        from wakfu_server.simple_item_actions import _idle

        _idle(db, owner, store.now())
        return mission_toolkit.settle(
            db,
            store,
            actual,
            token="sadida-trail-walk:" + uuid4().hex,
            kind="world_walk_checkpoint",
            reference=9816,
        )


def handle(session, scene_path):
    state, runtime = session.state, session.runtime
    if (state.character["map_id"], state.character["instance_id"]) != (
        MAP,
        0,
    ) or session.environment_blocked():
        return
    endpoint = ending([tuple(cell[k] for k in "xyz") for cell in scene_path])
    if endpoint is None:
        return
    owner = state.character["id"]
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id, generation=state.generation, character_id=owner
        )
        packets = settle(
            runtime.STORE, state.account_id, state.generation, owner, endpoint
        )
    if packets:
        session.publish_settled_quest_packets(packets)
