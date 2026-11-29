"""Record the authenticated public walk past the Dazzlosaurus entrance."""

from functools import lru_cache

from wakfu_server import native_interactive_activation, world_static
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.simple_item_actions import _idle


MAP = 1401
TRIGGER = 35086
QUEST = 5340
OBJECTIVE = 11298


@lru_cache(maxsize=1)
def footprint():
    source = next(
        (
            row
            for row in world_static.objects(MAP)
            if row["id"] == TRIGGER and row["type"] == "PositionTrigger"
        ),
        None,
    )
    if source is None:
        raise ValueError("Missing Dazzlosaurus approach trigger.")
    return frozenset(map(tuple, native_interactive_activation.decode(source)))


def ending(path):
    cells = footprint()
    if any(
        first not in cells and second in cells for first, second in zip(path, path[1:])
    ):
        return path[-1]
    return None


def settle(store, account_id, generation, owner, endpoint):
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, owner, selected=True)
        actual = store.character(account_id, owner, db)
        if (actual["map_id"], actual["instance_id"]) != (MAP, 0) or tuple(
            actual[key] for key in "xyz"
        ) != endpoint:
            return []
        journal = storage.load_locked(db, owner)
        if QUEST not in journal["running"] or OBJECTIVE in journal["objectives"]:
            return []
        _idle(db, owner, store.now())
        return mission_toolkit.settle(
            db,
            store,
            actual,
            token=f"misty-isle-dazzlosaurus-approach:{TRIGGER}",
            kind="world_walk_checkpoint",
            reference=TRIGGER,
        )


def handle(session, scene_path):
    state, runtime = session.state, session.runtime
    if (state.character["map_id"], state.character["instance_id"]) != (
        MAP,
        0,
    ) or session.environment_blocked():
        return
    endpoint = ending([tuple(cell[key] for key in "xyz") for cell in scene_path])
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
