"""Commit the native Sidimote trigger arrivals and background-read acknowledgements."""

from functools import lru_cache
import struct
from uuid import uuid4

from wakfu_server import native_interactive_activation, world_static
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.simple_item_actions import _idle

WALK = {
    1137: (32169, 4696, 9738, 9739),
    1210: (32172, 4697, 9743, 9744),
}
READ = {
    1137: (
        32170,
        129,
        4696,
        9739,
        9740,
        frozenset(((30, -165, 0), (30, -166, 0), (29, -165, 0), (31, -165, 0))),
    ),
    1212: (32171, 130, 4697, 9742, 9743, frozenset(((5986, 5985, 0), (5986, 5986, 0)))),
}


@lru_cache(maxsize=4)
def native_source(map_id, reference, kind):
    source = next(
        (row for row in world_static.objects(map_id) if row["id"] == reference), None
    )
    if source is None or source["type"] != kind or source["auto"] is not False:
        raise ValueError("Sidimote source differs from its installed map object")
    return source


@lru_cache(maxsize=2)
def footprint(map_id):
    reference, *_ = WALK[map_id]
    source = native_source(map_id, reference, "PositionTrigger")
    return frozenset(map(tuple, native_interactive_activation.decode(source)))


def enters(map_id, positions):
    cells = footprint(map_id)
    return any(
        prior not in cells and current in cells
        for prior, current in zip(positions, positions[1:])
    )


def _state_allowed(state, quest, predecessor, target):
    return (
        quest in state["running"]
        and predecessor in state["objectives"]
        and target not in state["objectives"]
    )


def _settle(session, kind, reference, quest, predecessor, target, points):
    state, runtime = session.state, session.runtime
    account, owner, generation = (
        state.account_id,
        state.character["id"],
        state.generation,
    )
    source_map = state.character["map_id"]
    with runtime.POSITIONS.account_barrier(account):
        runtime.flush_positions(
            account_id=account, generation=generation, character_id=owner
        )
        store = runtime.STORE
        with store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
            store.lock_character(db, account, generation, owner, selected=True)
            saved = store.character(account, owner, db)
            if (saved["map_id"], saved["instance_id"]) != (source_map, 0) or tuple(
                saved[key] for key in "xyz"
            ) not in points:
                return
            stage = storage.load_locked(db, owner)
            if not _state_allowed(stage, quest, predecessor, target):
                return
            _idle(db, owner, store.now())
            packets = mission_toolkit.settle(
                db,
                store,
                saved,
                token="sidimote-source:" + uuid4().hex,
                kind=kind,
                reference=reference,
            )
    if packets:
        session.publish_settled_quest_packets(packets)


def handle_walk(session, path):
    character = session.state.character
    map_id = character["map_id"]
    if (
        map_id not in WALK
        or character["instance_id"] != 0
        or session.environment_blocked()
    ):
        return
    positions = [tuple(cell[key] for key in "xyz") for cell in path]
    if not enters(map_id, positions):
        return
    reference, quest, prior, target = WALK[map_id]
    _settle(
        session,
        "world_walk_checkpoint",
        reference,
        quest,
        prior,
        target,
        (positions[-1],),
    )


def read_request(map_id, body):
    declaration = READ.get(map_id)
    if declaration is None or len(body) != 12:
        return None
    identity, action, parameter = struct.unpack(">qHH", body)
    return (
        declaration if (identity, action, parameter) == (declaration[0], 0, 0) else None
    )


def handle_read(session):
    state = session.state
    character = state.character
    map_id = character["map_id"]
    declaration = read_request(map_id, state.body)
    if declaration is None or character["instance_id"] != 0:
        return False
    if (
        not state.loaded
        or session.environment_blocked()
        or state.environment_ticket is not None
    ):
        return True
    reference, descriptor, quest, prior, target, approaches = declaration
    source = native_source(map_id, reference, "BackgroundDisplay")
    payload = bytes.fromhex(source["payload_hex"])
    placeholder = str(descriptor).encode()
    if struct.pack(">I", len(placeholder)) + placeholder not in payload:
        raise ValueError("Sidimote display differs from its native reading descriptor")
    _settle(
        session, "generic_action_completed", reference, quest, prior, target, approaches
    )
    return True
