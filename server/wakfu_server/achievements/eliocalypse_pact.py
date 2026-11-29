"""Original Eliocalypse cautious pledge and its private ordinary encounter."""

import struct

from . import storage

BINDING = "eliocalypse-five-cautious-pledge"
QUEST = 4994
PLEDGE_OBJECTIVE = 10293
VICTORY_OBJECTIVE = 10294
MAP = 527
STATUE = 33054
RECEIPT = f"quest-pledge:{BINDING}"
OCCUPATION = 33


def validate_binding(row):
    source = row["source"]
    if (
        (row["id"], row["quest_id"], row["objective_id"])
        != (BINDING, QUEST, VICTORY_OBJECTIVE)
        or (source["map_id"], source["id"], source["type"])
        != (MAP, STATUE, "PvpChangeState")
        or row["action"]["wire_action"] != 0
        or row["action"]["parameter"] != 0
        or row["action"]["effects"] != []
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or not row["approaches"]
        or any(
            len(cell) != 3
            or any(type(value) is not int for value in cell)
            or abs(cell[0] - source["x"]) + abs(cell[1] - source["y"]) != 1
            for cell in row["approaches"]
        )
    ):
        raise ValueError("Invalid original Eliocalypse pledge source")


def evidence(character, source_digest):
    return dict(
        kind="cautious_quest_pledge",
        quest_id=QUEST,
        objective_id=PLEDGE_OBJECTIVE,
        source_object=STATUE,
        source_sha256=source_digest,
        owner=character["id"],
        account_id=character["account_id"],
    )


def active(db, character, source_digest):
    row = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character["id"], RECEIPT),
    ).fetchone()
    return row is not None and row["payload"] == evidence(character, source_digest)


def interact(db, store, groups, character, row):
    """The qualified statue click records the pledge and offers its real target."""
    from . import source_quest_encounters as encounters
    from wakfu_server.ecology_feedback import information

    result = dict(handled=False, character=character, packets=[], target=None)
    source_digest = encounters._source_digest(row)
    if not active(db, character, source_digest):
        proof = evidence(character, source_digest)
        if encounters._eligible(db, store, character, row, activating_pledge=True):
            # Preserve an already recorded objective while enrolling from the
            # real statue on the first use of this authored route.
            if not storage.record_event(db, character["id"], RECEIPT, proof):
                raise ValueError("The existing Eliocalypse pledge receipt conflicts")
        else:
            result["packets"] = encounters._advance(
                db,
                store,
                character,
                dict(row, objective_id=PLEDGE_OBJECTIVE),
                event_key=RECEIPT,
                evidence=proof,
            )
    if encounters._eligible(db, store, character, row) is None:
        return result
    offer = encounters._finish_action(db, store, groups, character, row)
    offer["manual_attack"] = True
    offer["packets"] = [
        # The statue opens a local occupation before sending ACTIVATE. End
        # that specific occupation without enrolling the player in open PvP.
        (12088, struct.pack(">BhqI", 3, OCCUPATION, character["id"], 0)),
        *result["packets"],
        information(
            "Your cautious training pledge is active. Challenge the opponent "
            "that appeared beside you."
        ),
    ]
    return offer


def requires_normal_victory(db, character_id, fight_id):
    """Prevent a test command consuming this retryable private encounter."""
    from .source_quest_encounters import SCHEMA

    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s "
            "AND payload->>'schema'=%s AND payload->>'binding'=%s",
            (character_id, f"quest-source-fight:{fight_id}", SCHEMA, BINDING),
        ).fetchone()
        is not None
    )


def owns_group(db, character, members, group_key):
    """Preserve private publication after the group becomes an ongoing fight."""
    if group_key[:2] != (MAP, 0):
        return False
    from .source_quest_encounters import SCHEMA, _spawn_key

    row = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character["id"], _spawn_key({"id": BINDING})),
    ).fetchone()
    if row is None:
        return False
    saved = row["payload"]
    return (
        saved.get("schema") == SCHEMA
        and saved.get("binding") == BINDING
        and saved.get("owner") == character["id"]
        and saved.get("group_key") == list(group_key)
        and saved.get("members") == list(members)
    )
