"""Resolve the branch owner’s existing Éminence offer into one ordinary fight."""

import struct

from psycopg.types.json import Jsonb

from .pandalucia_ghost_ambush import SOURCE_TYPE

MAP = 848
ACTOR = -2251799934991988
REFERENCE, ACTION = 3116, 551
PLACEMENT = (108, 97, 0)
APPROACH = (107, 97, 0)
OFFER = "srambad-chapter-two-rescue"
ENTRANCE = 1702
ROSTER = [{"reference": 5158, "count": 1}]
ROOTS = ((2645, 11775, 6340), (2628, 11759, 6316))
GRAPH = tuple(
    edge for node, reply, bye in ROOTS for edge in ((node, reply, 0), (node, bye, 0))
)
BRANCHES = {4704: (20753, 9777, 9778), 4705: (20754, 9783, 9784)}
BINDINGS = frozenset(f"{OFFER}-{quest}" for quest in BRANCHES)
CHOICES = frozenset(struct.pack(">ii", node, reply) for node, reply, _ in ROOTS)


def criterion(quest):
    _, entrance, objective = BRANCHES[quest]
    return (
        f"IsAchievementRunning({quest}) and IsAchievementObjectiveComplete({entrance}) "
        f"and not IsAchievementObjectiveComplete({objective})"
    )


def source_for(quest):
    return dict(
        type=SOURCE_TYPE,
        id=BRANCHES[quest][0],
        map_id=MAP,
        auto=False,
        actor_id=ACTOR,
        reference_id=REFERENCE,
        action_id=ACTION,
        choices=[[node, reply] for node, reply, _ in ROOTS],
    )


def validate_binding(row):
    quest = row["quest_id"]
    if (
        quest not in BRANCHES
        or row["id"] != f"{OFFER}-{quest}"
        or row["objective_id"] != BRANCHES[quest][2]
        or row["mode"] != "encounter"
        or row["native_occupation_ms"] != 0
        or row["scenario"] is not None
        or row["approaches"] != []
        or row["source"] != source_for(quest)
        or row["roster"] != ROSTER
        or row["action"] != {"criterion": criterion(quest), "effects": []}
    ):
        raise ValueError("Invalid owned Éminence rescue branch")


def validate_native_source():
    from wakfu_server.npc_dialogue import catalog

    data = catalog()
    speaker = next((row for row in data["speakers"] if row["ref"] == REFERENCE), None)
    if speaker is None or speaker["actions"] != [
        {"type": 4, "id": ACTION, "criteria": ""}
    ]:
        raise ValueError("The installed Éminence speaker changed")
    for node, choice, bye in ROOTS:
        definition = data["node_index"][node]
        available = {row["id"]: row for row in definition["choices"]}
        if (
            not definition["criteria"]
            or available[bye]["type"] != 10
            or available[choice]["type"] != 5
            or " ".join(available[choice]["criteria"].split())
            != (
                "(IsAchievementRunning(4704) or IsAchievementRunning(4705)) and "
                "(IsAchievementObjectiveComplete(9776) or IsAchievementObjectiveComplete(9782))"
            )
        ):
            raise ValueError("An installed Éminence rescue choice changed")


def validate_placement(item):
    row = item["row"]
    if (
        item["choice_encounter"] != OFFER
        or (row["actor_id"], row["reference_id"], row["map_id"], row["instance_id"])
        != (ACTOR, REFERENCE, MAP, 0)
        or tuple(row[key] for key in "xyz") != PLACEMENT
        or tuple(item["interaction_anchor"][key] for key in "xyz") != APPROACH
        or row["action_ids"] != [ACTION]
        or any(list(edge) not in item["graph"] for edge in GRAPH)
        or any(node not in item.get("native_opening_roots", ()) for node, _, _ in ROOTS)
    ):
        raise ValueError("The rescue must use the existing headquarters speaker")


def _branch(db, store, character):
    from wakfu_server.achievements import source_quest_encounters as source

    if (character["map_id"], character["instance_id"]) != (MAP, 0):
        return None
    if (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s "
            "AND starts_with(event_key,%s) AND payload @> %s LIMIT 1",
            (
                character["id"],
                f"mission-toolkit:transport_entered:{ENTRANCE}:",
                Jsonb(dict(kind="transport_entered", map_id=MAP, reference=ENTRANCE)),
            ),
        ).fetchone()
        is None
    ):
        return None
    candidates = [
        row
        for row in source._all_bindings()
        if row["id"] in BINDINGS
        and source._publication(db, row) is not None
        and source._eligible(db, store, character, row) is not None
    ]
    if len(candidates) > 1:
        raise ValueError("Conflicting Éminence rescue branches")
    return next(iter(candidates), None)


def opening_root(db, store, character):
    from wakfu_server import dungeon_criteria, npc_dialogue
    from wakfu_server.achievements import storage
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    if _branch(db, store, character) is None:
        return None
    state = storage.load_locked(db, character["id"])
    authority = queries_from_state(state)
    nodes = npc_dialogue.catalog()["node_index"]
    # The newer 2010 greeting takes priority when both original roots are eligible.
    return next(
        (
            node
            for node, _, _ in ROOTS
            if dungeon_criteria.evaluate(
                store, nodes[node]["criteria"], character=character, queries=authority
            )
        ),
        None,
    )


def accepted(session, character, body, packets):
    from wakfu_server.npc_dialogue import NODE_RESPONSE

    return (
        (character["map_id"], character["instance_id"]) == (MAP, 0)
        and body in CHOICES
        and getattr(session, "quest_conversation_actor_id", None) == ACTOR
        and session.node_id is None
        and (NODE_RESPONSE, struct.pack(">i", 0)) in packets
    )


def start(store, groups, account_id, generation, location, session, body, packets):
    from wakfu_server import quest_npc
    from wakfu_server.achievements import (
        conversation,
        source_quest_encounters as source,
    )
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.paid_containers import _leased_owner

    if not accepted(session, location, body, packets):
        raise ValueError("Éminence requires the accepted rescue offer")
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        owner = store.character(account_id, location["id"], db)
        _guard(db, owner["id"])
        publication = quest_npc.publication(db)
        if (
            publication is None
            or conversation._digest(publication[0]) != session.quest_publication_sha256
        ):
            raise ValueError("The Éminence rescue offer is unavailable")
        speaker, placement = quest_npc._row(db, ACTOR, publication)
        validate_placement(placement)
        binding = _branch(db, store, owner)
        if binding is None or not quest_npc._nearby_placement(
            owner, speaker, placement
        ):
            raise ValueError(
                "The Éminence rescue requires the current owner's entered branch"
            )
        return source._finish_action(db, store, groups, owner, binding)


def owns_group(db, character, monsters, group_key):
    from wakfu_server.achievements import source_quest_encounters as source

    if tuple(group_key[:2]) != (MAP, 0) or character["map_id"] != MAP:
        return False
    rows = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=ANY(%s)",
        (character["id"], [source._spawn_key({"id": value}) for value in BINDINGS]),
    ).fetchall()
    return any(
        receipt.get("schema") == source.SCHEMA
        and receipt.get("binding") in BINDINGS
        and receipt.get("owner") == character["id"]
        and receipt.get("group_key") == list(group_key)
        and receipt.get("members") == list(monsters)
        for row in rows
        for receipt in (row["payload"],)
    )


def requires_normal_victory(db, character_id, fight_id):
    from wakfu_server.achievements.source_quest_encounters import SCHEMA

    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND "
            "event_key=%s AND payload->>'schema'=%s AND payload->>'binding'=ANY(%s)",
            (character_id, f"quest-source-fight:{fight_id}", SCHEMA, list(BINDINGS)),
        ).fetchone()
        is not None
    )
