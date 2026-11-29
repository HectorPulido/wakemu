"""Owned arrival-house exit through the captured native position trigger.

The installed exit cinematic uses an older Astrub coordinate system. Keep the
captured gameplay edge and objective without running that incompatible scene.
"""

import struct

MAP_ID = 895
ELEMENT_ID = 35386
ACTION_ID = 5
QUEST_ID = 5568
OBJECTIVE_ID = 11509
TRIGGER_CELL = (0, 1, 0)
# Official frame7210 ends the approach at(-1,1,0), then7211 sends WALKON.
CAPTURED_POSITIONS = frozenset((TRIGGER_CELL, (-1, 1, 0)))
DESTINATION = dict(map_id=527, instance_id=0, x=7, y=156, z=0)
EVENT_KEY = "astrub-house-exit:11509"
ARRIVAL_ACHIEVEMENT_ID = 5165
ARRIVAL_OBJECTIVE_ID = 10636
ARRIVAL_DEFINITION_SHA256 = (
    "a5b1cf1d188c155fa4e23808ceac2e17f511d2f6c00ed50e9229dd092fb16c19"
)


def handles_activation(character, body):
    return (
        isinstance(character, dict)
        and (character.get("map_id"), character.get("instance_id", 0)) == (MAP_ID, 0)
        and isinstance(body, bytes)
        and len(body) >= 8
        and struct.unpack_from(">q", body)[0] == ELEMENT_ID
    )


def _authorized_position(character, approved_positions=()):
    if (character.get("map_id"), character.get("instance_id", 0)) != (MAP_ID, 0):
        raise ValueError("Astrub house exit belongs to another scene")
    position = tuple(character.get(key) for key in ("x", "y", "z"))
    if position in CAPTURED_POSITIONS:
        return
    if (
        not isinstance(approved_positions, (tuple, list, set, frozenset))
        or not 1 <= len(approved_positions) <= 257
        or any(
            not isinstance(cell, tuple)
            or len(cell) != 3
            or any(type(value) is not int for value in cell)
            for cell in approved_positions
        )
    ):
        raise ValueError("Astrub house exit is outside its native trigger")
    approved = frozenset(approved_positions)
    if position not in approved or TRIGGER_CELL not in approved:
        raise ValueError("Astrub house exit is outside its native trigger")


def _route():
    from wakfu_server.combat_terrain import map_geometry

    position = [DESTINATION[key] for key in ("x", "y", "z")]
    if position not in map_geometry(DESTINATION["map_id"])["cells"]:
        raise ValueError(
            "Captured Astrub arrival position is not installed walkable ground"
        )
    return dict(
        source_map=MAP_ID,
        interactive_element_id=ELEMENT_ID,
        destination_id=0,
        direction=3,
        destination=dict(DESTINATION),
    )


def _receipt_payload(character_id):
    return dict(
        kind="captured_astrub_house_exit",
        character_id=character_id,
        quest_id=QUEST_ID,
        objective_id=OBJECTIVE_ID,
        element_id=ELEMENT_ID,
        source_map=MAP_ID,
        destination=dict(DESTINATION),
    )


def settle_arrival_achievement(db, store, character):
    """Settle the hidden arrival marker from this owner's committed house exit."""
    from wakfu_server.achievements import (
        earned_achievement_links,
        mission_dependencies,
        storage,
    )
    from wakfu_server.achievements.conversation import _digest

    character_id = character["id"]
    before = storage.load_locked(db, character_id)
    if (
        ARRIVAL_ACHIEVEMENT_ID in before["completed"]
        or OBJECTIVE_ID not in before["objectives"]
        or (QUEST_ID not in before["running"] and QUEST_ID not in before["completed"])
    ):
        return []

    receipt = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character_id, EVENT_KEY),
    ).fetchone()
    if receipt is None or receipt["payload"] != _receipt_payload(character_id):
        return []

    row = db.execute(
        "SELECT data->'native' AS definition FROM native_quest_metadata_definitions "
        "WHERE revision="
        "(SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1) "
        "AND definition_id=%s",
        (ARRIVAL_ACHIEVEMENT_ID,),
    ).fetchone()
    definition = None if row is None else row["definition"]
    if (
        not isinstance(definition, dict)
        or _digest(definition) != ARRIVAL_DEFINITION_SHA256
    ):
        return []

    now_ms = int(store.now().timestamp() * 1000)
    planned = earned_achievement_links.plan(
        before,
        definition,
        ARRIVAL_OBJECTIVE_ID,
        character=character,
        store=store,
        now_ms=now_ms,
    )
    if not planned[3]:
        return []
    result = mission_dependencies.settle(
        db,
        store,
        character,
        before,
        planned,
        {ARRIVAL_ACHIEVEMENT_ID: definition},
        (),
        now_ms=now_ms,
    )
    return result["packets"]


def begin(store, account_id, generation, character, body, *, approved_positions=()):
    """Commit the exit objective and owned map transition in one transaction."""
    if (
        not isinstance(body, bytes)
        or len(body) != 12
        or struct.unpack(">qHH", body) != (ELEMENT_ID, ACTION_ID, 0)
    ):
        raise ValueError("Invalid native Astrub house exit activation")
    _authorized_position(character, approved_positions)
    route = _route()
    from wakfu_server.achievements import (
        storage,
        mission_progress,
        mission_dependencies,
    )

    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        current = store.character(account_id, character["id"], db)
        _authorized_position(current, approved_positions)
        if tuple(current[key] for key in ("x", "y", "z")) != tuple(
            character[key] for key in ("x", "y", "z")
        ):
            raise ValueError("Astrub house exit position changed during activation")
        before = storage.load_locked(db, current["id"])
        if (
            QUEST_ID not in before["running"]
            or 11508 not in before["objectives"]
            or OBJECTIVE_ID in before["objectives"]
        ):
            raise ValueError(
                "Complete the introduction before leaving the arrival house"
            )
        row = db.execute(
            "SELECT data FROM native_quest_metadata_definitions WHERE revision="
            "(SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1) "
            "AND definition_id=%s",
            (QUEST_ID,),
        ).fetchone()
        if row is None or row["data"]["native"].get("d") != QUEST_ID:
            raise ValueError("Missing native Astrub arrival mission definition")
        definition = row["data"]["native"]
        now_ms = int(store.now().timestamp() * 1000)
        planned = mission_progress.advance_objective(
            before,
            definition,
            OBJECTIVE_ID,
            character=current,
            store=store,
            now_ms=now_ms,
        )
        if not storage.record_event(
            db,
            current["id"],
            EVENT_KEY,
            _receipt_payload(current["id"]),
        ):
            raise ValueError(
                "Astrub house exit receipt already exists without progress"
            )
        outcome = mission_dependencies.settle(
            db,
            store,
            current,
            before,
            planned,
            {QUEST_ID: definition},
            (),
            now_ms=now_ms,
        )
        saved = store.transition_map_in_transaction(
            db,
            account_id,
            generation,
            current["id"],
            current,
            route["destination"],
        )
        arrival_packets = settle_arrival_achievement(db, store, saved)
    return dict(
        character=saved,
        packets=(*outcome["packets"], *arrival_packets),
        route=route,
    )
