"""Persistent ordinary native doors; dungeon progression owns its own gates."""

from functools import lru_cache
import hashlib
import math
import struct

from wakfu_server import world_static
from wakfu_server.environment_interactions import _guard, _position
from wakfu_server.inventory_items import _lease

_STADIUM_MAP = 1035
_STADIUM_SURVEY = 2768
_STADIUM_ROUTE_DOORS = {
    26256: (-23, -15, 0),
    26257: (-23, -51, 0),
    26281: (-26, -129, -23),
}
_NATIVE_CLOSED_DOOR = "01020000000602000101000001010000000000"
_SCHOOL_LABYRINTH_MAP = 1019
_SCHOOL_LABYRINTH_QUEST = 2788
_SCHOOL_PASSAGE_DOORS = {25726: (48, -38, 0)}
_XELORIUM_TEMPLE_MAP = 926
_XELORIUM_TEMPLE_QUEST = 2431
_XELORIUM_LIGHT_CLOSED_DOOR = "01020000000602000101000000010000000000"
_XELORIUM_PASSAGE_DOORS = {
    25013: (0, -53, -24),
    25014: (1, -53, -24),
    25015: (2, -53, -24),
    24934: (-4, -48, -24),
    24935: (-4, -47, -24),
    24936: (-4, -46, -24),
    24924: (-24, -86, -24),
    24925: (-24, -87, -24),
    24926: (-24, -88, -24),
    24927: (125, -72, 0),
    24928: (126, -72, 0),
    24929: (127, -72, 0),
}

_OSAMOSA_ANTECHAMBER_MAP = 1289
_OSAMOSA_ENTRANCE_QUEST = 4750
_OSAMOSA_PASSAGE_DOORS = {32614: (1, -9, 0)}
_OSAMOSA_LOCKED_DOOR = "01020000000602000101010001010000000000"
_OSAMOSA_EXIT = 32594
_OSAMOSA_HIDDEN_EXIT = "01020000000602000100010000000000000000"


def _is_public_stadium(character):
    return (
        character is not None
        and character["map_id"] == _STADIUM_MAP
        and character.get("instance_id", 0) == 0
    )


def _has_quest_passage(store, character, quest_id):
    with store.connection() as db:
        return (
            db.execute(
                "SELECT 1 FROM character_achievement_progress WHERE character_id=%s "
                "AND (state->'running' @> jsonb_build_array(%s::integer) "
                "OR state->'completed' @> jsonb_build_array(%s::integer))",
                (character["id"], quest_id, quest_id),
            ).fetchone()
            is not None
        )


def _stadium_survey_open(store, character):
    return _has_quest_passage(store, character, _STADIUM_SURVEY)


def _passage_open(store, character, quest_id):
    if quest_id == _SCHOOL_LABYRINTH_QUEST:
        # This door occupies teleporter 25725. Destination 2333 requires
        # either native Active flag, which can outlive quest completion.
        from wakfu_server.dungeon_achievement_authority import queries

        try:
            active = queries(store, character["id"])["IsAchievementActive"]
            return active(quest_id) or active(2789)
        except ValueError:
            return False
    if quest_id == _OSAMOSA_ENTRANCE_QUEST:
        with store.connection() as db:
            return (
                db.execute(
                    "SELECT 1 FROM character_achievement_progress WHERE character_id=%s "
                    "AND state->'completed' @> jsonb_build_array(%s::integer)",
                    (character["id"], quest_id),
                ).fetchone()
                is not None
            )
    if quest_id == _STADIUM_SURVEY:
        return _stadium_survey_open(store, character)
    return _has_quest_passage(store, character, quest_id)


def _passage(character):
    if _is_public_stadium(character):
        return _STADIUM_SURVEY, _STADIUM_ROUTE_DOORS, {_NATIVE_CLOSED_DOOR}
    if (
        character is not None
        and character["map_id"] == _SCHOOL_LABYRINTH_MAP
        and character.get("instance_id", 0) == 0
    ):
        return _SCHOOL_LABYRINTH_QUEST, _SCHOOL_PASSAGE_DOORS, {_NATIVE_CLOSED_DOOR}
    if (
        character is not None
        and character["map_id"] == _XELORIUM_TEMPLE_MAP
        and character.get("instance_id", 0) == 0
    ):
        return (
            _XELORIUM_TEMPLE_QUEST,
            _XELORIUM_PASSAGE_DOORS,
            {
                _NATIVE_CLOSED_DOOR,
                _XELORIUM_LIGHT_CLOSED_DOOR,
            },
        )
    if (
        character is not None
        and character["map_id"] == _OSAMOSA_ANTECHAMBER_MAP
        and character.get("instance_id", 0) == 0
    ):
        return _OSAMOSA_ENTRANCE_QUEST, _OSAMOSA_PASSAGE_DOORS, {_OSAMOSA_LOCKED_DOOR}
    return None


def project_quest_snapshots(store, character, rows):
    """Open only an eligible public story's required original passage."""
    passage = _passage(character)
    if passage is None:
        return
    quest_id, doors, closed_payloads = passage
    gates = [
        row
        for row in rows
        if row["id"] in doors and row["payload_hex"] in closed_payloads
    ]
    exits = [
        row
        for row in rows
        if quest_id == _OSAMOSA_ENTRANCE_QUEST
        and row["id"] == _OSAMOSA_EXIT
        and row["payload_hex"] == _OSAMOSA_HIDDEN_EXIT
    ]
    if not (gates or exits) or not _passage_open(store, character, quest_id):
        return
    from wakfu_server.dungeon_object_states import physical_door_payload, state_payload

    opened = physical_door_payload(opened=True).hex()
    for row in gates:
        row["payload_hex"] = opened
    if exits:
        visible = state_payload(visible=True, usable=True, state_id=1).hex()
        for row in exits:
            row["payload_hex"] = visible


def request(body):
    if type(body) is not bytes or len(body) != 12:
        raise ValueError("Invalid native door request")
    identity, action, parameter = struct.unpack(">qHH", body)
    if identity <= 0 or action not in (17, 18) or parameter:
        raise ValueError("Unsupported ordinary door action")
    return identity, 0 if action == 17 else 1


def _native(map_id, identity):
    return next(
        (
            row
            for row in world_static.objects(map_id)
            if row["id"] == identity and row["type"] == "Door"
        ),
        None,
    )


def _qualified(row, map_id, identity):
    native = _native(map_id, identity)
    if row is None or native is None:
        raise ValueError("Door is not an admitted ordinary public door")
    if (
        row["payload_sha256"]
        != hashlib.sha256(bytes.fromhex(native["payload_hex"])).hexdigest()
    ):
        raise ValueError("Door definition belongs to a different native catalog")
    return dict(row)


def _definition(db, map_id, identity):
    row = db.execute(
        "SELECT * FROM environment_door_definitions WHERE map_id=%s AND object_id=%s",
        (map_id, identity),
    ).fetchone()
    return _qualified(row, map_id, identity)


def definition(store, map_id, identity):
    with store.connection() as db:
        try:
            return _definition(db, map_id, identity)
        except ValueError:
            return None


def state_packet(rule, state):
    if type(state) is not int or state not in (0, 1):
        raise ValueError("Ordinary door cannot change locked or unknown states")
    payload = bytearray.fromhex(rule["state_payload_hex"])
    if len(payload) != 19 or payload[:7] != bytes.fromhex("01020000000602"):
        raise ValueError("Invalid original door synchronization")
    # bEI decodes state, visible/usable, bj, bk, bh, Z, additional actions.
    # bBk.dfi makes bk/bh true only when closed. Retain every unrelated flag.
    payload[7:9] = struct.pack(">h", state)
    payload[12] = payload[13] = state
    return 12344, struct.pack(">qH", rule["object_id"], len(payload)) + payload


def interact(store, account_id, generation, character, body, *, blocked=False):
    identity, desired = request(body)
    if blocked or character.get("instance_id", 0) != 0:
        raise ValueError("Ordinary public door is unavailable in this scene")
    for axis in ("x", "y", "z"):
        value = character[axis]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("Invalid door interaction position")
    with store.connection() as db:
        _lease(store, db, account_id, generation, character["id"])
        _guard(db, character["id"])
        if character["map_id"] == 1409:
            from wakfu_server import (
                misty_sanctuary_barriers,
                misty_sanctuary_controller,
            )

            if (
                identity in misty_sanctuary_barriers.DOOR_IDS
                and misty_sanctuary_controller.enabled(db)
            ):
                raise ValueError("The crucible controls this sanctuary door")
        rule = _definition(db, character["map_id"], identity)
        _position(character, rule)
        db.execute("SELECT pg_advisory_xact_lock(%s,%s)", (rule["map_id"], identity))
        row = db.execute(
            "SELECT state FROM environment_door_states "
            "WHERE map_id=%s AND instance_id=0 AND object_id=%s FOR UPDATE",
            (rule["map_id"], identity),
        ).fetchone()
        current = rule["initial_state"] if row is None else row["state"]
        if current not in (0, 1):
            raise ValueError("Door is locked or owned by another authority")
        # Never close the gate through an actor already standing in its cell.
        if (
            desired == 1
            and db.execute(
                "SELECT 1 FROM characters c JOIN sessions s ON s.character_id=c.id "
                "AND s.account_id=c.account_id WHERE c.map_id=%s AND c.instance_id=0 "
                "AND c.x=%s AND c.y=%s AND c.z=%s AND c.deleted_at IS NULL "
                "AND s.expires_at>%s LIMIT 1",
                (rule["map_id"], rule["x"], rule["y"], rule["z"], store.now()),
            ).fetchone()
        ):
            raise ValueError("Door cell is occupied")
        db.execute(
            "INSERT INTO environment_door_states(map_id,instance_id,object_id,state) "
            "VALUES(%s,0,%s,%s) ON CONFLICT(map_id,instance_id,object_id) "
            "DO UPDATE SET state=EXCLUDED.state",
            (rule["map_id"], identity, desired),
        )
        return {
            "object_id": identity,
            "state": desired,
            "replay": current == desired,
            "packet": state_packet(rule, desired),
        }


def _states(store, map_id, instance_id, object_ids=None):
    if type(instance_id) is not int or instance_id != 0:
        return ()
    if object_ids is not None and not object_ids:
        return ()
    scope = "" if object_ids is None else " AND d.object_id=ANY(%s)"
    parameters = (instance_id, map_id)
    if object_ids is not None:
        parameters += (sorted(object_ids),)
    with store.connection() as db:
        rows = db.execute(
            "SELECT d.*,COALESCE(s.state,d.initial_state) AS current_state "
            "FROM environment_door_definitions d LEFT JOIN environment_door_states s "
            "ON s.map_id=d.map_id AND s.object_id=d.object_id AND s.instance_id=%s "
            "WHERE d.map_id=%s" + scope + " ORDER BY d.object_id",
            parameters,
        ).fetchall()
        return tuple(
            (_qualified(r, map_id, r["object_id"]), r["current_state"]) for r in rows
        )


def snapshots(store, map_id, instance_id, object_ids=None):
    return tuple(
        state_packet(rule, state)
        for rule, state in _states(store, map_id, instance_id, object_ids)
        if object_ids is None or rule["object_id"] in object_ids
    )


@lru_cache(maxsize=128)
def _has_installed_door(map_id):
    return any(
        row["type"] == "Door" for row in world_static._MAPS.get(map_id, {}).values()
    )


def blocked_cells(store, map_id, instance_id):
    # Ordinary rows qualify only with an installed native Door placement.
    # Story passages and sanctuary collision are checked separately below.
    if (
        world_static.objects is world_static._IMMUTABLE_OBJECT_PROVIDER
        and not _has_installed_door(map_id)
    ):
        return frozenset()
    return frozenset(
        (rule["x"], rule["y"], rule["z"])
        for rule, state in _states(store, map_id, instance_id)
        if state == 1
    )


def _touches_passage(movement, doors):
    """Skip owner lookups away from a door. Native navigation still checks Z."""
    start = movement.get("start_position")
    steps = movement.get("steps")
    if not isinstance(start, dict) or not isinstance(steps, (list, tuple)):
        return True
    cells = {(x, y) for x, y, _ in doors.values()}
    x, y = start.get("x"), start.get("y")
    if type(x) is not int or type(y) is not int:
        return True
    for step in steps:
        if not isinstance(step, dict):
            return True
        dx, dy = step.get("dx"), step.get("dy")
        if type(dx) is not int or type(dy) is not int:
            return True
        nx, ny = x + dx, y + dy
        if (nx, ny) in cells:
            return True
        # navigation.closed_doors also checks both sides of diagonals.
        if dx and dy and ((nx, y) in cells or (x, ny) in cells):
            return True
        x, y = nx, ny
    return False


def validate_movement(store, character, movement):
    """Reject ordinary exploration paths crossing a closed native door.

    Existing movement geometry and private dungeon frontier checks retain their
    authority. A diagonal cannot cut a closed doorway through either cardinal
    intermediate cell on the same floor.
    """
    blocked = blocked_cells(store, character["map_id"], character.get("instance_id", 0))
    passage = _passage(character)
    if passage is not None:
        quest_id, doors, _ = passage
        if _touches_passage(movement, doors) and not _passage_open(
            store, character, quest_id
        ):
            blocked = blocked.union(doors.values())
    if character["map_id"] == 1409 and character.get("instance_id", 0) == 0:
        from wakfu_server.misty_sanctuary_barriers import DOOR_CELLS, closed_cells

        sanctuary = closed_cells(store, character, movement)
        if sanctuary is not None:
            blocked = (blocked - DOOR_CELLS).union(sanctuary)
    from wakfu_server.spatial_native import get_spatial

    return tuple(
        get_spatial().call(
            "navigation.closed_doors", request=movement, blocked=sorted(blocked)
        )
    )
