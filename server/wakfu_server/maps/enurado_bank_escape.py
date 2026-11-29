"""Local physical relay for the missing forward Bank floor connection."""
from dataclasses import dataclass
from hashlib import sha256
import struct
import time

MAP_ID = 850
PREPARE = 22876
RELAY = 22632
PREPARE_POSITION = (-2, -9, 0)
RELAY_POSITION = (103, 94, 0)
DESTINATION = (220, 216, 0)
DURATION = 3.0
PREPARED = "enurado-bank-service-panel:prepared"
SOURCE_PINS = {
    PREPARE: "5f4ea2f54fe800bbcf42c23f2eb5bf68ff43c884a1b0553d50afdc29daafa606",
    RELAY: "9081d10b9a4a26fccc1b6b9680c1141bd2a1eedd401aff4d9c6f3be680be2418",
}


@dataclass(frozen=True)
class Operation:
    owner: int
    account: int
    generation: str
    position: tuple
    deadline: float


def selection(character, body):
    if (
        character is None
        or (character["map_id"], character["instance_id"]) != (MAP_ID, 0)
        or len(body) != 12
    ):
        return None
    identity, action, parameter = struct.unpack(">qHH", body)
    return identity if identity in SOURCE_PINS and action == parameter == 0 else None


def _source(character, identity):
    from wakfu_server import world_static

    original = next(
        (row for row in world_static.objects(MAP_ID) if row["id"] == identity), None
    )
    expected = PREPARE_POSITION if identity == PREPARE else RELAY_POSITION
    if (
        original is None
        or original["type"] != "GenericActivableInteractiveElement"
        or sha256(bytes.fromhex(original["payload_hex"])).hexdigest()
        != SOURCE_PINS[identity]
        or tuple(original[key] for key in "xyz") != expected
    ):
        raise ValueError("The bank's native service control is unavailable")
    position = tuple(character[key] for key in "xyz")
    if position[2] != expected[2] or (
        abs(position[0] - expected[0]) + abs(position[1] - expected[1]) != 1
    ):
        raise ValueError("Stand beside the bank's service control")
    return position


def _qualified(db, store, account, generation, location, identity):
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.achievements import storage

    _leased_owner(store, db, account, generation, location)
    _guard(db, location["id"])
    actual = store.character(account, location["id"], db)
    if selection(actual, struct.pack(">qHH", identity, 0, 0)) != identity:
        raise ValueError("The bank controls require their public bank floor")
    state = storage.load_locked(db, actual["id"])
    if not (
        1993 in state["completed"]
        and 1994 in state["running"]
        and 4034 not in state["objectives"]
    ):
        raise ValueError("The service route opens only during the bank escape")
    return actual, _source(actual, identity)


def prepare(store, account, generation, location, *, clock=time.monotonic):
    with store.connection() as db:
        actual, position = _qualified(db, store, account, generation, location, PREPARE)
        if _prepared(db, actual):
            return None
        return Operation(
            actual["id"], account, generation, position, clock() + DURATION
        )


def _prepared(db, character):
    return db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], PREPARED),
    ).fetchone() == {
        "payload": {
            "kind": "reviewed_bank_service_panel",
            "source": PREPARE,
            "owner": character["id"],
        }
    }


def complete(store, account, generation, location, operation, *, clock=time.monotonic):
    from wakfu_server.achievements import storage

    if (
        (operation.owner, operation.account, operation.generation)
        != (location["id"], account, generation)
        or tuple(location[key] for key in "xyz") != operation.position
        or clock() < operation.deadline
    ):
        return False
    with store.connection() as db:
        actual, position = _qualified(db, store, account, generation, location, PREPARE)
        if position != operation.position:
            return False
        storage.record_event(
            db,
            actual["id"],
            PREPARED,
            {
                "kind": "reviewed_bank_service_panel",
                "source": PREPARE,
                "owner": actual["id"],
            },
        )
        return True


def cross(store, account, generation, location):
    from wakfu_server import mission_transport
    from wakfu_server.combat_geometry import published_geometry

    with store.connection() as db:
        actual, _ = _qualified(db, store, account, generation, location, RELAY)
        if not _prepared(db, actual):
            raise ValueError(
                "Check the service panel near the bank entrance before using this relay"
            )
        if DESTINATION not in published_geometry(MAP_ID).cells:
            raise ValueError("The bank relay landing is outside the native floor")
        route = {
            "direction": -1,
            "destination": {
                "map_id": MAP_ID,
                "instance_id": 0,
                **dict(zip("xyz", DESTINATION)),
            },
        }
        saved, packets = mission_transport.public_transition_locked(
            db, store, account, generation, actual, route["destination"]
        )
        return route, saved, packets
