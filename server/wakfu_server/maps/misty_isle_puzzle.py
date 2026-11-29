"""Original sliding-number board for the public Misty Isle quest site."""

from functools import lru_cache
from struct import pack

from wakfu_server import (
    native_interactive_activation,
    owned_world_tile_trial,
    world_static,
)
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.ecology_feedback import information
from wakfu_server.simple_item_actions import _idle


MAP, SOURCE, QUEST, OBJECTIVE = 1401, 35170, 5333, 11267
ENTRANCE = (-48, -154, 0)
CELLS = [(x, y, 0) for y in (-155, -154) for x in (-51, -50, -49)]
START = CELLS[-1]
EDGES = [
    (origin, target)
    for origin, first in enumerate(CELLS)
    for target, second in enumerate(CELLS)
    if abs(first[0] - second[0]) + abs(first[1] - second[1]) == 1
]
BOARD = dict(
    schema=owned_world_tile_trial.SCHEMA,
    cells=[list(point) for point in CELLS],
    edges=[list(edge) for edge in EDGES],
    initial=[4, 1, 3, 2, 5, 0],
    goal=[1, 2, 3, 4, 5, 0],
    display_width=3,
    evidence="Original arrangement on verified connected public floor west of the Misty Isle trigger.",
)
STATE_PREFIX = "misty-isle-puzzle:5333:"
INSTRUCTIONS = (
    "Enter at (-49, -154) from the east. Step to slide a tile. Goal: 1 2 3 / 4 5 _."
)


@lru_cache(maxsize=1)
def footprint():
    from wakfu_server.combat_geometry import published_geometry

    source = next(
        (
            row
            for row in world_static.objects(MAP)
            if row["id"] == SOURCE and row["type"] == "PositionTrigger"
        ),
        None,
    )
    if source is None:
        raise ValueError("Missing native Misty Isle trigger")
    trigger = frozenset(map(tuple, native_interactive_activation.decode(source)))
    floor = published_geometry(MAP)
    if (
        ENTRANCE not in trigger
        or trigger.intersection(CELLS)
        or START not in floor.outgoing.get(ENTRANCE, ())
        or any(CELLS[j] not in floor.outgoing.get(CELLS[i], ()) for i, j in EDGES)
    ):
        raise ValueError("Misty Isle puzzle differs from its committed floor")
    return trigger


def play(path, current):
    """Advance from an already accepted contiguous movement path."""
    for origin, target in zip(path, path[1:]):
        if origin == target:
            continue
        if current and current["stage"] == "active":
            if tuple(current["position"]) == origin and target in CELLS:
                current = owned_world_tile_trial.advance(
                    BOARD,
                    current,
                    {"kind": "move", "from": list(origin), "to": list(target)},
                )["state"]
                if current["stage"] == "success":
                    break
                continue
            current = owned_world_tile_trial.advance(
                BOARD, current, {"kind": "decline"}
            )["state"]
        if (origin, target) == (ENTRANCE, START):
            attempt = 1 if current is None else current["attempt"] + 1
            current = owned_world_tile_trial.begin(BOARD, START, attempt=attempt)
    return current


def _entered_trigger(path, trigger):
    return any(
        first not in trigger and target in trigger
        for first, target in zip(path, path[1:])
    )


def _settle(store, account_id, generation, character_id, path, trigger):
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character_id, selected=True)
        actual = store.character(account_id, character_id, db)
        if (actual["map_id"], actual["instance_id"]) != (MAP, 0) or tuple(
            actual[axis] for axis in "xyz"
        ) != path[-1]:
            return []
        journal = storage.load_locked(db, character_id)
        if (
            actual["level"] < 230
            or QUEST not in journal["running"]
            or OBJECTIVE in journal["objectives"]
        ):
            return []
        _idle(db, character_id, store.now())
        latest = db.execute(
            "SELECT payload FROM character_achievement_events "
            "WHERE character_id=%s AND event_key LIKE %s "
            "ORDER BY (payload->>'revision')::bigint DESC LIMIT 1",
            (character_id, STATE_PREFIX + "%"),
        ).fetchone()
        previous = latest["payload"]["state"] if latest else None
        current = play(path, previous)
        packets = []
        if (previous is None or previous["stage"] != "active") and _entered_trigger(
            path, trigger
        ):
            packets.append(information(INSTRUCTIONS))
        if current == previous:
            return packets
        revision = latest["payload"]["revision"] + 1 if latest else 1
        if not storage.record_event(
            db,
            character_id,
            STATE_PREFIX + str(revision),
            dict(revision=revision, state=current),
        ):
            raise ValueError("Misty Isle puzzle movement was already recorded")
        if current["stage"] == "success":
            settled = mission_toolkit.settle(
                db,
                store,
                actual,
                token=f"misty-isle-puzzle-solved:{QUEST}",
                kind="world_walk_checkpoint",
                reference=SOURCE,
            )
            if (13832, pack(">qi", character_id, OBJECTIVE)) not in settled:
                raise ValueError("Misty Isle puzzle objective binding is unavailable")
            packets.extend(settled)
            packets.append(
                information("The tiles are in order. Activate the resonances.")
            )
        elif current["stage"] == "active":
            labels = ["_" if tile == 0 else str(tile) for tile in current["tiles"]]
            packets.append(
                information(
                    "Tiles: " + " ".join(labels[:3]) + " / " + " ".join(labels[3:])
                )
            )
        return packets


def handle(session, scene_path):
    """Consume only the ordinary movement dispatcher's already approved path."""
    state, runtime = session.state, session.runtime
    if (
        state.character["map_id"] != MAP
        or state.character.get("instance_id", 0)
        or session.environment_blocked()
    ):
        return
    path = [tuple(cell[axis] for axis in "xyz") for cell in scene_path]
    if len(path) < 2:
        return
    trigger = footprint()
    if not (any(point in CELLS for point in path) or _entered_trigger(path, trigger)):
        return
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        packets = _settle(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character["id"],
            path,
            trigger,
        )
    if packets:
        session.publish_settled_quest_packets(packets)
