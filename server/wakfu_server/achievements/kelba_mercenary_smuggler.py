"""Own the Kelba bridge ambush started by the authenticated native ferry reply."""

import struct
from dataclasses import dataclass

BINDING = "kelba-mercenary-2559-5077"
SOURCE_TYPE = "NpcDialogueChoice"
MAP = 943
ACTOR = -2251799935503591
REFERENCE = 3591
ACTION = 677
NODE = 3142
CHOICE = 7827
QUEST = 2559
OBJECTIVE = 5077
ROSTER = (3595, 3596, 3597)
FIGHT_APPROACH = (-100, 89, -50)
NATIVE_CRITERION = "GetInstanceId() == 943 && IsAchievementRunning(2559)"
CRITERION = (
    "IsAchievementRunning(2559) && !IsAchievementObjectiveComplete(5077) && !IsHero()"
)
CHOICE_BODY = struct.pack(">ii", NODE, CHOICE)


def native_source():
    return dict(
        type=SOURCE_TYPE,
        id=CHOICE,
        map_id=MAP,
        auto=False,
        actor_id=ACTOR,
        reference_id=REFERENCE,
        action_id=ACTION,
        node_id=NODE,
        choice_id=CHOICE,
    )


def validate_binding(row):
    if (
        row["id"] != BINDING
        or (row["quest_id"], row["objective_id"]) != (QUEST, OBJECTIVE)
        or row["mode"] != "encounter"
        or row["native_occupation_ms"] != 0
        or row["scenario"] is not None
        or row["approaches"] != []
        or row["source"] != native_source()
        or row["action"] != {"criterion": CRITERION, "effects": []}
        or row["roster"] != [dict(reference=reference, count=1) for reference in ROSTER]
    ):
        raise ValueError("Kelba bridge ambush lost its reviewed ferry source")


@dataclass(frozen=True)
class BridgeAdmission:
    """Constructor-only authority from the owner's durable ferry fight receipt."""

    fight_id: int
    player_id: int
    account_id: int
    bandits: tuple

    def placement_plans(self, fight, monsters, plans):
        player = fight.actors.get(self.player_id)
        if (
            fight.id != self.fight_id
            or fight.phase != "placement"
            or player is None
            or not player.controlled
            or player.owner_id != self.account_id
            or set(monsters) != set(self.bandits)
            or set(plans) != set(self.bandits)
        ):
            raise ValueError("Kelba bridge placement differs from its admitted fight")
        for identity, reference in zip(self.bandits, ROSTER):
            actor = fight.actors[identity]
            monster = monsters[identity]
            if (
                (monster["map_id"], monster["instance_id"]) != (MAP, 0)
                or (monster["id"], monster["ref"]) != (identity, reference)
                or actor.controlled
                or actor.team == player.team
                or actor.effect_stats is not None
                or plans[identity][:2] != (reference, (3523, 1, 0))
            ):
                raise ValueError("Kelba bridge bandit or innate states changed")
        # These borrowed actors cancel every hit indefinitely. The ferry victory
        # encounter has no scripted unlock. Omit only that exact constructor
        # state, before it creates a listener, without dispelling later effects.
        return {}


def admit_bridge(character, fight_id, row, payload, group_key, monsters):
    from wakfu_server.achievements import source_quest_encounters as source

    validate_binding(row)
    if (
        (character["map_id"], character["instance_id"]) != (MAP, 0)
        or tuple(group_key[:2]) != (MAP, 0)
        or payload.get("source_sha256") != source._source_digest(row)
        or tuple(member["ref"] for member in monsters) != ROSTER
    ):
        raise ValueError("Kelba bridge fight lacks its original ferry ambush")
    return BridgeAdmission(
        fight_id,
        character["id"],
        character["account_id"],
        tuple(member["id"] for member in monsters),
    )


def validate_native_source():
    from wakfu_server.npc_dialogue import catalog

    native = catalog()
    speaker = next((row for row in native["speakers"] if row["ref"] == REFERENCE), None)
    node = native["node_index"].get(NODE)
    if (
        speaker is None
        or speaker["actions"] != [{"type": 4, "id": ACTION, "criteria": ""}]
        or node is None
        or not any(
            choice["id"] == CHOICE
            and choice["type"] == 7
            and choice["criteria"] == NATIVE_CRITERION
            for choice in node["choices"]
        )
    ):
        raise ValueError("Kelba bridge ambush lost its installed dialogue choice")


def accepted(session, character, body, packets):
    from wakfu_server.npc_dialogue import NODE_RESPONSE

    return (
        (character["map_id"], character["instance_id"]) == (MAP, 0)
        and body == CHOICE_BODY
        and getattr(session, "quest_conversation_actor_id", None) == ACTOR
        and session.node_id is None
        and (NODE_RESPONSE, struct.pack(">i", 0)) in packets
    )


def spawn_origin(geometry, position):
    from wakfu_server.combat_geometry import reachable

    if FIGHT_APPROACH not in reachable(position, geometry.cells, geometry.outgoing):
        raise ValueError("The bridge bandits require an open route to the clearing")
    return FIGHT_APPROACH


def waiting_group(store, members, group_id):
    """Identify the still-available ferry ambush during owner-only scene replay."""
    if tuple(m["ref"] for m in members) != ROSTER:
        return False
    from wakfu_server.achievements import source_quest_encounters as source

    row = next((r for r in source._all_bindings() if r["id"] == BINDING), None)
    if row is None:
        return False
    with store.connection() as db:
        saved = db.execute(
            """
            SELECT a.character_id, a.payload
            FROM character_achievement_events a
            JOIN character_achievement_progress p USING (character_id)
            JOIN combat_groups g ON g.map_id=%s AND g.instance_id=0 AND g.group_id=%s
            WHERE a.event_key=%s AND g.status='available' AND g.fight_id IS NULL
              AND g.members=a.payload->'members'
              AND p.state->'running' @> to_jsonb(%s::int)
              AND NOT (p.state->'objectives' @> to_jsonb(%s::int))
            """,
            (
                MAP,
                group_id,
                f"quest-source-actor:{-members[0]['id']}",
                QUEST,
                OBJECTIVE,
            ),
        ).fetchone()
        if not saved:
            return False
        receipt = saved["payload"]
        return (
            receipt.get("schema") == source.SCHEMA
            and receipt.get("owner") == saved["character_id"]
            and receipt.get("binding") == BINDING
            and receipt.get("source_sha256") == source._source_digest(row)
            and receipt.get("group_key") == [MAP, 0, group_id]
            and receipt.get("members") == list(members)
            and source._publication(db, row) is not None
        )


def start(store, groups, account_id, generation, location, session, body, packets):
    from wakfu_server import quest_npc
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.ecology_feedback import information
    from wakfu_server.achievements import (
        conversation,
        source_quest_encounters as source,
    )
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.paid_containers import _leased_owner

    if not accepted(session, location, body, packets):
        raise ValueError("Kelba bridge ambush requires the accepted ferry reply")
    row = next((r for r in source._all_bindings() if r["id"] == BINDING), None)
    if row is None:
        raise ValueError("Kelba bridge ambush is unavailable")
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        current = store.character(account_id, location["id"], db)
        _guard(db, current["id"])
        published = quest_npc.publication(db)
        if (
            published is None
            or conversation._digest(published[0]) != session.quest_publication_sha256
            or source._publication(db, row) is None
        ):
            raise ValueError("Kelba bridge ambush is unavailable")
        speaker, placement = quest_npc._row(db, ACTOR, published)
        if (
            (current["map_id"], current["instance_id"]) != (MAP, 0)
            or speaker["reference_id"] != REFERENCE
            or speaker["action_ids"] != [ACTION]
            or [NODE, CHOICE, 0] not in placement["graph"]
            or not quest_npc._nearby_placement(current, speaker, placement)
            or source._eligible(db, store, current, row) is None
        ):
            raise ValueError(
                "Kelba bridge ambush requires its current selected contract"
            )
        origin = spawn_origin(
            published_geometry(MAP), tuple(current[axis] for axis in "xyz")
        )
        result = source._finish_action(
            db, store, groups, current, row, spawn_origin=origin
        )
        result["manual_attack"] = True
        result["packets"].append(
            information(
                "Follow the road north to (-100, 89) and attack the bandits in the clearing."
            )
        )
        return result
