"""Position-bound Zulnara claim and Lebbocq report for the Swamp sequel."""

from psycopg.types.json import Jsonb

from wakfu_server import quest_inventory
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.simple_item_actions import _idle


QUEST, DEFENSE_REPORT, INTRODUCE, WIN, CLAIM, REPORT = (
    5346,
    11187,
    11188,
    11189,
    11190,
    11191,
)
DUNGEON_MAP, HUT_MAP = 1419, 1431
ORB = 32423
COMMAND = "!supplies swamp"
POSITIONS = {
    "introduce": (DUNGEON_MAP, -1, -2, 0),
    "claim": (DUNGEON_MAP, 1, -38, 0),
    "report": (HUT_MAP, -2, -42, 0),
}
DUNGEON_SCOPE = (
    "i.instance_id=%s AND m.character_id=%s AND m.session_generation=%s "
    "AND m.status='active' AND i.status IN ('active','completed') "
    "AND i.context_route_key='native_dungeon_200' "
    "AND (i.definition_id,i.template_id,i.start_map_id)=(200,192,1419) "
    "AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id)=(1401,34979,4686) "
)
DUNGEON_MEMBERSHIP = (
    " FROM dungeon_instances i "
    "JOIN dungeon_instance_members m USING(instance_id,party_id) "
    "JOIN dungeon_room_runs r USING(instance_id,party_id) "
)
CLAIM_FACTS = {
    "quest_id": QUEST,
    "objective_id": CLAIM,
    "map_id": DUNGEON_MAP,
    "dungeon_id": 200,
    "position": list(POSITIONS["claim"][1:]),
    "reference": ORB,
    "quantity": 1,
}


def _key(objective):
    return f"misty-isle-swamp-finale:{objective}"


def _position(character):
    return tuple(character[key] for key in ("map_id", "x", "y", "z"))


def _at_station(character, order):
    if character is None or _position(character) != POSITIONS[order]:
        return False
    return (
        character["instance_id"] == 0
        if order == "report"
        else character["instance_id"] > 0
    )


def _introduction_room(db, owner, generation):
    return db.execute(
        "SELECT 1"
        + DUNGEON_MEMBERSHIP
        + "WHERE "
        + DUNGEON_SCOPE
        + "AND r.status='active' AND r.current_room=1 FOR SHARE OF i,m NOWAIT",
        (owner["instance_id"], owner["id"], generation),
    ).fetchone()


def _final_victory(db, owner, generation):
    return db.execute(
        "SELECT f.id AS fight_id"
        + DUNGEON_MEMBERSHIP
        + "JOIN dungeon_room_encounters e ON e.instance_id=i.instance_id "
        "AND e.room_order=r.current_room AND e.result_revision=r.revision "
        "JOIN combat_fights f ON f.id=e.fight_id "
        "JOIN combat_fight_participants p ON p.fight_id=f.id "
        "AND p.character_id=m.character_id AND p.team=e.player_team "
        "WHERE "
        + DUNGEON_SCOPE
        + "AND p.account_id=%s AND r.status='completed' AND r.current_room=2 "
        "AND r.current_room=jsonb_array_length(r.rooms) "
        "AND e.encounter_scope='main' AND e.status='victory' AND f.status='finished' "
        'AND e.result @> \'{"victory":true,"completed":true}\'::jsonb '
        "FOR SHARE OF i,m NOWAIT",
        (owner["instance_id"], owner["id"], generation, owner["account_id"]),
    ).fetchone()


def _settle(db, store, owner, objective, facts):
    token = _key(objective)
    packets = mission_toolkit.settle(
        db, store, owner, token, "generic_action_completed", objective
    )
    journal = storage.load_locked(db, owner["id"])
    if (
        objective not in journal["objectives"]
        or (objective == REPORT and QUEST not in journal["completed"])
        or not storage.record_event(db, owner["id"], token, facts)
    ):
        raise ValueError("The Swamp expedition could not record this step.")
    return packets


def _introduce(db, store, owner, generation, objectives):
    if INTRODUCE in objectives:
        return [], ["Zulnara is expecting you. Defeat the final clan guardian."]
    if DEFENSE_REPORT not in objectives:
        raise ValueError("Report both defenses to Bworkana before meeting Zulnara.")
    if _introduction_room(db, owner, generation) is None:
        raise ValueError("Meet Zulnara in the first room of your clan dungeon.")
    packets = _settle(
        db,
        store,
        owner,
        INTRODUCE,
        {
            "quest_id": QUEST,
            "objective_id": INTRODUCE,
            "map_id": DUNGEON_MAP,
            "position": list(POSITIONS["introduce"][1:]),
            "instance_id": owner["instance_id"],
            "dungeon_id": 200,
        },
    )
    return packets, ["Zulnara heard your request. Defeat the final clan guardian."]


def _claim(db, store, owner, generation, objectives):
    if CLAIM in objectives:
        return [], [f"Return to Lebbocq's hut and use {COMMAND} report."]
    if not {INTRODUCE, WIN} <= objectives:
        raise ValueError("Meet Zulnara and defeat the final clan guardian first.")
    victory = _final_victory(db, owner, generation)
    if victory is None:
        raise ValueError("Ask for the orb inside your own completed clan dungeon.")
    packets = _settle(
        db,
        store,
        owner,
        CLAIM,
        {
            **CLAIM_FACTS,
            "instance_id": owner["instance_id"],
            "fight_id": victory["fight_id"],
        },
    )
    if not any(
        item["reference"] == ORB for item in quest_inventory.load(db, owner["id"])
    ):
        packets.append(quest_inventory.grant(db, owner["id"], ORB, 1)["quest_packet"])
    return packets, [f"Orb received. Return to Lebbocq's hut and use {COMMAND} report."]


def _report(db, store, owner, objectives):
    receipt = db.execute(
        "SELECT 1 FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s AND payload @> %s",
        (owner["id"], _key(CLAIM), Jsonb(CLAIM_FACTS)),
    ).fetchone()
    if CLAIM not in objectives or receipt is None:
        raise ValueError("Collect the orb from Zulnara before reporting to Lebbocq.")
    packets = _settle(
        db,
        store,
        owner,
        REPORT,
        {
            "quest_id": QUEST,
            "objective_id": REPORT,
            "map_id": HUT_MAP,
            "position": list(POSITIONS["report"][1:]),
            "completed_prerequisite": CLAIM,
        },
    )
    return packets, [
        "Lebbocq recorded the expedition. Keep the orb for the Swamp generator."
    ]


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    parts = text.lower().split()
    if parts == COMMAND.split():
        return [], [
            f"Use {COMMAND} introduce near Zulnara, claim after the final victory, or report at the hut."
        ]
    if len(parts) != 3 or parts[:2] != COMMAND.split() or parts[2] not in POSITIONS:
        raise ValueError(f"Use {COMMAND} for the Swamp expedition steps.")
    order = parts[2]
    hint = {
        "introduce": "Stand beside Zulnara near the entrance of the clan dungeon.",
        "claim": "Stand beside Zulnara near the far exit of the completed clan dungeon.",
        "report": "Stand at the work area inside Lebbocq's hut.",
    }[order]
    if not loaded or blocked or not _at_station(character, order):
        raise ValueError(hint)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if (
            not _at_station(owner, order)
            or owner["instance_id"] != character["instance_id"]
        ):
            raise ValueError(hint)
        _idle(db, owner["id"], store.now())
        journal = storage.load_locked(db, owner["id"])
        if QUEST in journal["completed"]:
            return [], ["Lebbocq has already recorded this expedition."]
        if QUEST not in journal["running"]:
            raise ValueError("Join Lebbocq's Swamp expedition first.")
        objectives = set(journal["objectives"])
        if order == "introduce":
            return _introduce(db, store, owner, generation, objectives)
        if order == "claim":
            return _claim(db, store, owner, generation, objectives)
        return _report(db, store, owner, objectives)
