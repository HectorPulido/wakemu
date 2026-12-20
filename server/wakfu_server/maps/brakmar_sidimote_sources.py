"""Commit national mine arrivals and mercenary contract background reads."""

from functools import lru_cache
import struct
from uuid import uuid4

from wakfu_server import native_interactive_activation, world_static
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.simple_item_actions import _idle

WALK = {
    1134: (30699, 4265, 8820, 8821),
    1208: (31451, 4285, 8956, 8957),
    1137: (32169, 4696, 9738, 9739),
    1210: (32172, 4697, 9743, 9744),
}
READ = {
    (1137, 32170): (
        129,
        4696,
        9739,
        9740,
        frozenset(((30, -165, 0), (30, -166, 0), (29, -165, 0), (31, -165, 0))),
    ),
    (1212, 32171): (
        130,
        4697,
        9742,
        9743,
        frozenset(((5986, 5985, 0), (5986, 5986, 0))),
    ),
    (1211, 32166): (128, 4693, 9709, 9710, frozenset(((8468, 8470, 0),))),
    (911, 32152): (127, 4692, 9703, 9704, frozenset(((-61, -101, 0), (-60, -100, 0)))),
    # Mount Zinit's four independent pillars accept only their native approaches.
    (1122, 27966): (
        118,
        3575,
        None,
        7447,
        frozenset(((11, 9, 0), (11, 7, 0), (10, 8, 0), (12, 8, 0))),
    ),
    (1122, 27967): (
        119,
        3575,
        None,
        7448,
        frozenset(((31, -37, 0), (31, -39, 0), (30, -38, 0), (32, -38, 0))),
    ),
    (1122, 27968): (
        120,
        3575,
        None,
        7449,
        frozenset(((-4, -39, 0), (-4, -41, 0), (-3, -40, 0))),
    ),
    (1122, 27969): (121, 3575, None, 7450, frozenset(((12, -70, 0), (13, -71, 0)))),
    # Crocabulia's remains have a zero mask and an impassable marker. Require
    # a deliberate read from a connected adjacent tile on the same ice level.
    (504, 18214): (
        83,
        3727,
        None,
        7740,
        frozenset(((23, -25, 0), (25, -25, 0), (24, -26, 0), (24, -24, 0))),
    ),
}


@lru_cache(maxsize=8)
def native_source(map_id, reference, kind):
    source = next(
        (row for row in world_static.objects(map_id) if row["id"] == reference), None
    )
    if source is None or source["type"] != kind or source["auto"] is not False:
        raise ValueError("Mercenary source differs from its installed map object")
    return source


@lru_cache(maxsize=4)
def footprint(map_id):
    reference, *_ = WALK[map_id]
    source = native_source(map_id, reference, "PositionTrigger")
    return frozenset(map(tuple, native_interactive_activation.decode(source)))


@lru_cache(maxsize=4)
def _trigger_columns(map_id):
    return frozenset((x, y) for x, y, _ in footprint(map_id))


def enters(map_id, positions):
    """Count only outside-to-inside transitions on the committed walk."""
    cells = footprint(map_id)
    columns = _trigger_columns(map_id)
    previous_inside = None
    for point in positions:
        # A rail can raise the sole walkable surface above the authored
        # trigger. Treat it as inside on both sides of the crossing.
        inside = point in cells or (
            point[:2] in columns
            and native_interactive_activation.walkon_floor_matches(
                map_id, cells, (point,)
            )
        )
        if previous_inside is False and inside:
            return True
        previous_inside = inside
    return False


def _state_allowed(state, quest, predecessor, target):
    return (
        quest in state["running"]
        and (predecessor is None or predecessor in state["objectives"])
        and target not in state["objectives"]
    )


def _entered_storeroom(db, character):
    """Require the member's actual room-two door arrival in Boarthroom Estate."""
    return (
        db.execute(
            "SELECT 1 FROM dungeon_instances i "
            "JOIN dungeon_instance_members m USING(instance_id) "
            "JOIN dungeon_room_runs r USING(instance_id) "
            "JOIN dungeon_transition_outbox o USING(instance_id,character_id) "
            "WHERE i.instance_id=%s AND m.character_id=%s "
            "AND i.status='active' AND m.status='active' "
            "AND i.definition_id=145 AND i.start_map_id=911 AND r.current_room>=2 "
            "AND o.transition_kind='door' AND o.status='acknowledged' "
            "AND o.source_instance_id=i.instance_id AND o.destination_instance_id=i.instance_id "
            "AND o.source_map_id=911 AND o.destination_map_id=911 "
            "AND (o.destination_x,o.destination_y,o.destination_z)=(-62,-96,0) LIMIT 1",
            (character["instance_id"], character["id"]),
        ).fetchone()
        is not None
    )


def _settle(session, kind, reference, quest, predecessor, target, points):
    state, runtime = session.state, session.runtime
    account, owner, generation = (
        state.account_id,
        state.character["id"],
        state.generation,
    )
    source_map = state.character["map_id"]
    source_instance = state.character["instance_id"] if reference == 32152 else 0
    with runtime.POSITIONS.account_barrier(account):
        runtime.flush_positions(
            account_id=account, generation=generation, character_id=owner
        )
        store = runtime.STORE
        with store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
            store.lock_character(db, account, generation, owner, selected=True)
            saved = store.character(account, owner, db)
            if (saved["map_id"], saved["instance_id"]) != (
                source_map,
                source_instance,
            ) or tuple(saved[key] for key in "xyz") not in points:
                return
            if reference == 32152 and not _entered_storeroom(db, saved):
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
    if len(body) != 12:
        return None
    identity, action, parameter = struct.unpack(">qHH", body)
    declaration = READ.get((map_id, identity))
    if declaration is None or action or parameter:
        return None
    return (identity, *declaration)


def handle_read(session):
    state = session.state
    character = state.character
    map_id = character["map_id"]
    declaration = read_request(map_id, state.body)
    if declaration is None or bool(character["instance_id"]) != (map_id == 911):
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
