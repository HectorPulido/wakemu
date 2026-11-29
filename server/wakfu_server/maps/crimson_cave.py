"""Walk the installed Crimson cave floor and deliberately operate its mechanism."""

from functools import lru_cache
from hashlib import sha256
from struct import pack

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.simple_item_actions import _idle


MAP, QUEST, PREVIOUS_QUEST = 1488, 5717, 5716
BRIEFING, OBJECTIVE = 11707, 11708
MECHANISM, DESCRIPTOR = 36089, 1601
POSITION = (-20, -3, -4)
APPROACHES = frozenset((POSITION, (-20, -2, -4)))
MARKERS = {
    (-8, -1, 0): 36149,
    (-8, 0, 0): 36150,
    (-8, 1, 0): 36151,
}
SOURCE_SHA256 = "32df4a5e448ca9ab1552da163e126b9f21154ef56399cc2342953735c461b9ac"

REQUEST = pack(">qHH", MECHANISM, 0, 0)
COMMAND = "!supplies crimson mechanism"
CROSSING = "crimson-cave:5717:crossing"
ACTIVATION = "crimson-cave:5717:mechanism"
CROSSING_HINT = (
    "Follow the entrance passage west through the marker at (-8, 0), then "
    "continue to the mechanism at (-20, -3)."
)
MECHANISM_INSTRUCTIONS = (
    "Stand beside the mechanism at (-20, -2) and activate it. "
    f"If it has no click option, use {COMMAND}."
)
MECHANISM_HINT = f"Trail surveyed. {MECHANISM_INSTRUCTIONS}"
EXIT_HINT = (
    "The survey is recorded. Return to the entrance and re-enter the cave "
    "to take the deeper passage."
)


def _at_cave(character):
    return character is not None and (
        character["map_id"],
        character["instance_id"],
    ) == (MAP, 0)


def _position(character):
    return tuple(character[axis] for axis in "xyz")


@lru_cache(maxsize=1)
def _verify_sources():
    from wakfu_server import world_static

    objects = {
        row["id"]: row
        for row in world_static.objects(MAP)
        if row["id"] in {*MARKERS.values(), MECHANISM}
    }
    if any(
        object_id not in objects
        or objects[object_id]["type"] != "PositionTrigger"
        or _position(objects[object_id]) != point
        for point, object_id in MARKERS.items()
    ):
        raise ValueError("The cave trail markers are unavailable.")
    mechanism = objects.get(MECHANISM)
    if (
        mechanism is None
        or mechanism["type"] != "GenericActivableInteractiveElement"
        or mechanism["auto"] is not False
        or _position(mechanism) != POSITION
        or sha256(bytes.fromhex(mechanism["payload_hex"])).hexdigest() != SOURCE_SHA256
    ):
        raise ValueError("The cave mechanism is unavailable.")


def marked_crossing(path):
    """Use an east-to-west step into an installed marker on an accepted path."""
    return next(
        (
            target
            for origin, target in zip(path, path[1:])
            if origin[0] == -7 and target in MARKERS
        ),
        None,
    )


def _active(owner, journal):
    return (
        owner["level"] >= 156
        and PREVIOUS_QUEST in journal["completed"]
        and QUEST in journal["running"]
        and BRIEFING in journal["objectives"]
    )


def _read_event(db, owner, key):
    row = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (owner, key),
    ).fetchone()
    return row["payload"] if row is not None else None


def _crossing_facts(marker):
    return {
        "map_id": MAP,
        "instance_id": 0,
        "quest_id": QUEST,
        "trigger_id": MARKERS[marker],
        "marker": list(marker),
    }


def _saved_owner(store, db, account, generation, character_id):
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
    store.lock_character(db, account, generation, character_id, selected=True)
    return store.character(account, character_id, db)


def record_crossing(store, account, generation, character_id, path):
    """Persist a privately earned crossing after the native walk commits."""
    marker = marked_crossing(path)
    if marker is None:
        return False
    _verify_sources()
    with store.connection() as db:
        owner = _saved_owner(store, db, account, generation, character_id)
        if not _at_cave(owner) or _position(owner) != path[-1]:
            return False
        journal = storage.load_locked(db, character_id)
        if not _active(owner, journal) or OBJECTIVE in journal["objectives"]:
            return False
        _idle(db, character_id, store.now())
        if _read_event(db, character_id, CROSSING) is not None:
            return False
        return storage.record_event(db, character_id, CROSSING, _crossing_facts(marker))


def requested(character, body):
    return _at_cave(character) and body == REQUEST


def activate(store, account, generation, character, *, command=False):
    """Use the existing mechanism and settle only the pending owner objective."""
    if not _at_cave(character):
        return None
    character_id = character["id"]
    with store.connection() as db:
        owner = _saved_owner(store, db, account, generation, character_id)
        if not _at_cave(owner) or _position(owner) != _position(character):
            raise ValueError("Your position changed before using the cave mechanism.")
        journal = storage.load_locked(db, character_id)
        if not _active(owner, journal):
            if command:
                raise ValueError("Speak to the Amnesiac before surveying the cave.")
            return None
        _verify_sources()
        if OBJECTIVE in journal["objectives"]:
            return [], EXIT_HINT
        if _position(owner) not in APPROACHES:
            raise ValueError("Stand beside the mechanism at (-20, -2).")
        _idle(db, character_id, store.now())
        if _read_event(db, character_id, CROSSING) not in [
            _crossing_facts(marker) for marker in MARKERS
        ]:
            raise ValueError(CROSSING_HINT)
        packets = mission_toolkit.settle(
            db,
            store,
            owner,
            ACTIVATION,
            "generic_action_completed",
            MECHANISM,
        )
        after = storage.load_locked(db, character_id)
        if OBJECTIVE not in after["objectives"]:
            raise ValueError("The cave mechanism could not record your survey.")
        storage.record_event(
            db,
            character_id,
            ACTIVATION,
            {
                "map_id": MAP,
                "instance_id": 0,
                "quest_id": QUEST,
                "object_id": MECHANISM,
                "descriptor_id": DESCRIPTOR,
                "objective_id": OBJECTIVE,
                "position": list(_position(owner)),
            },
        )
        return packets, EXIT_HINT


def receive(store, account, generation, character, text, *, loaded, blocked):
    """Offer the same selected mechanism when its original click is hidden."""
    words = text.lower().split()
    if words == ["!supplies", "crimson"]:
        return [], [CROSSING_HINT, MECHANISM_INSTRUCTIONS]
    if words != COMMAND.split():
        raise ValueError(f"Use {COMMAND} beside the cave mechanism.")
    if not loaded or blocked or not _at_cave(character):
        raise ValueError("Use the mechanism while exploring the entrance to the cave.")
    packets, message = activate(store, account, generation, character, command=True)
    return packets, [message]
