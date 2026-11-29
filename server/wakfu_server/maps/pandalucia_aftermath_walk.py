"""Settle the Pandalucia statue visit only on a committed walk after dark."""

from functools import lru_cache
from uuid import uuid4

from wakfu_server import native_interactive_activation, world_clock, world_static
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.simple_item_actions import _idle

MAP = 1252
SOURCE = 32119
QUEST = 4662
PANDIEGO = 9590
STATUE = 9597


@lru_cache(maxsize=1)
def footprint():
    source = next(row for row in world_static.objects(MAP) if row["id"] == SOURCE)
    return frozenset(map(tuple, native_interactive_activation.decode(source)))


def ending(path):
    if len(path) < 2:
        return None
    cells = footprint()
    if any(
        previous not in cells and current in cells
        for previous, current in zip(path, path[1:])
    ):
        return path[-1]
    return None


def settle(store, account_id, generation, owner, endpoint):
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, owner["id"], selected=True)
        actual = store.character(account_id, owner["id"], db)
        if (
            actual["map_id"] != MAP
            or actual["instance_id"] != 0
            or tuple(actual[key] for key in ("x", "y", "z")) != endpoint
        ):
            return ()
        phase = storage.load_locked(db, actual["id"])
        if (
            QUEST not in phase["running"]
            or PANDIEGO not in phase["objectives"]
            or STATUE in phase["objectives"]
        ):
            return ()
        _idle(db, actual["id"], store.now())
        if world_clock.daytime(world_clock.current_time_ms()):
            from wakfu_server.ecology_feedback import information

            return [information("Return to the statue after dark.")]
        return mission_toolkit.settle(
            db,
            store,
            actual,
            token=f"pandalucia-statue-walk:{uuid4().hex}",
            kind="world_walk_checkpoint",
            reference=SOURCE,
        )


def handle(session, scene_path):
    state, runtime = session.state, session.runtime
    if (
        state.character["map_id"] != MAP
        or state.character.get("instance_id", 0)
        or session.environment_blocked()
    ):
        return
    endpoint = ending(
        [tuple(cell[key] for key in ("x", "y", "z")) for cell in scene_path]
    )
    if endpoint is None:
        return
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        packets = settle(
            runtime.STORE, state.account_id, state.generation, state.character, endpoint
        )
    if packets:
        session.publish_settled_quest_packets(packets)
