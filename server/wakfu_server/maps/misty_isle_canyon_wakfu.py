"""Local Canyon supply settlement and post-victory examination of the source."""

from psycopg.types.json import Jsonb

from wakfu_server import quest_inventory
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity
from wakfu_server.misty_isle_canyon import MAP, WORK_AREA
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle


QUEST = 5344
DUNGEON_MAP, DUNGEON, EXAM_POSITION = 1415, 198, (6, -58, 0)
WIN, EXAM, REPORT = 11310, 11311, 11312
GENERATOR_OBJECTIVE, ORB = 11204, 32421
DELIVERIES = ((11308, 31767, 2), (11309, 24029, 50))
COMMAND = "!supplies cavern"
EXAM_FACTS = {
    "quest_id": QUEST,
    "map_id": DUNGEON_MAP,
    "objective_id": EXAM,
    "action": "examine",
    "dungeon_id": DUNGEON,
    "position": list(EXAM_POSITION),
}
REPORT_FACTS = {
    "quest_id": QUEST,
    "map_id": MAP,
    "objective_id": REPORT,
    "action": "report",
    "completed_prerequisite": EXAM,
}


def _key(event):
    return f"misty-isle-canyon-wakfu:{event}"


def _at_station(character):
    if character is None:
        return False
    position = tuple(character[k] for k in "xyz")
    if character["map_id"] == DUNGEON_MAP:
        return character["instance_id"] > 0 and position == EXAM_POSITION
    return (character["map_id"], character["instance_id"]) == (
        MAP,
        0,
    ) and position in WORK_AREA


def _settle(db, store, owner, event, facts):
    actor_id = owner["id"]
    token = _key(event)
    packets = mission_toolkit.settle(
        db, store, owner, token, "generic_action_completed", event
    )
    journal = storage.load_locked(db, actor_id)
    if event == QUEST:
        earned = QUEST in journal["running"]
    elif event == REPORT:
        earned = REPORT in journal["objectives"] and QUEST in journal["completed"]
    else:
        earned = event in journal["objectives"]
    if not earned or not storage.record_event(db, actor_id, token, facts):
        raise ValueError("The Canyon expedition could not record this step.")
    return packets


def _final_victory(db, owner, generation):
    """Pin the examination to this selected participant's exact final encounter."""
    return db.execute(
        "SELECT f.id AS fight_id FROM dungeon_instances i "
        "JOIN dungeon_instance_members m USING(instance_id,party_id) "
        "JOIN dungeon_room_runs r USING(instance_id,party_id) "
        "JOIN dungeon_room_encounters e ON e.instance_id=i.instance_id "
        "AND e.room_order=r.current_room AND e.result_revision=r.revision "
        "JOIN combat_fights f ON f.id=e.fight_id "
        "JOIN combat_fight_participants p ON p.fight_id=f.id "
        "AND p.character_id=m.character_id AND p.team=e.player_team "
        "WHERE i.instance_id=%s AND m.character_id=%s AND p.account_id=%s "
        "AND m.session_generation=%s AND m.status='active' "
        "AND i.status IN ('active','completed') AND i.context_route_key='native_dungeon_198' "
        "AND (i.definition_id,i.template_id,i.start_map_id)=(198,190,1415) "
        "AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id)=(1401,34977,4684) "
        "AND r.status='completed' AND r.current_room=2 "
        "AND r.current_room=jsonb_array_length(r.rooms) "
        "AND e.encounter_scope='main' AND e.status='victory' AND f.status='finished' "
        'AND e.result @> \'{"victory":true,"completed":true}\'::jsonb '
        "FOR SHARE OF i,m NOWAIT",
        (owner["instance_id"], owner["id"], owner["account_id"], generation),
    ).fetchone()


def _grant_orb(db, owner):
    """Grant from the same final report transaction, with a durable entitlement."""
    actor_id = owner["id"]
    journal = storage.load_locked(db, actor_id)
    objectives = set(journal["objectives"])
    if QUEST not in journal["completed"] or not {WIN, EXAM, REPORT} <= objectives:
        raise ValueError("The Canyon expedition has no completed source report.")
    if GENERATOR_OBJECTIVE in objectives:
        return []
    report = db.execute(
        "SELECT 1 FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s AND payload @> %s",
        (actor_id, _key(REPORT), Jsonb(REPORT_FACTS)),
    ).fetchone()
    if report is None:
        raise ValueError("The Canyon expedition could not find its source report.")
    if not storage.record_event(
        db,
        actor_id,
        _key(ORB),
        {"kind": "misty_isle_canyon_orb_report", "reference": ORB, "quantity": 1},
    ):
        return []
    if any(item["reference"] == ORB for item in quest_inventory.load(db, actor_id)):
        return []
    return [quest_inventory.grant(db, actor_id, ORB, 1)["quest_packet"]]


def _pay(db, store, owner, objectives):
    pending = [row for row in DELIVERIES if row[0] not in objectives]
    if not pending:
        return [], [
            "Supplies already received. Defeat the final guardian in the Canyon dungeon."
        ]
    if any(
        complete_owned_item_quantity(owner, (reference,)) < quantity
        for _, reference, quantity in pending
    ):
        raise ValueError("Bring two Primount Tails and fifty Ogrest Tears to the camp.")
    _idle(db, owner["id"], store.now())
    packets = []
    for objective, reference, quantity in pending:
        owner, changes, debits = _payment(
            db, store, owner, {"group_cod": reference, "group_coe": quantity}
        )
        if sum(row["consumed"] for row in debits) != quantity:
            raise ValueError("The camp could not receive all the supplies.")
        packets.extend(changes)
        packets.extend(
            _settle(
                db,
                store,
                owner,
                objective,
                {
                    "quest_id": QUEST,
                    "map_id": MAP,
                    "action": "pay",
                    "objective_id": objective,
                    "item": reference,
                    "quantity": quantity,
                },
            )
        )
    return packets, [
        "Supplies received. Defeat the final guardian in the Canyon dungeon."
    ]


def _camp(db, store, owner, order, journal):
    objectives = set(journal["objectives"])
    if QUEST in journal["completed"]:
        return [], ["The camp has already recorded the source report."]
    if QUEST not in journal["running"]:
        if not {5332, 5343} <= set(journal["completed"]):
            raise ValueError("Complete the Canyon excavation assignment first.")
        if order != "start":
            return [], [f"Use {COMMAND} start to join the next Canyon expedition."]
        _idle(db, owner["id"], store.now())
        packets = _settle(
            db,
            store,
            owner,
            QUEST,
            {"quest_id": QUEST, "map_id": MAP, "action": "start"},
        )
        return packets, [
            f"Use {COMMAND} pay to give the camp two Primount Tails and fifty Ogrest Tears."
        ]
    if order == "pay":
        return _pay(db, store, owner, objectives)
    if order == "report":
        if (
            EXAM not in objectives
            or db.execute(
                "SELECT 1 FROM character_achievement_events "
                "WHERE character_id=%s AND event_key=%s AND payload @> %s",
                (owner["id"], _key(EXAM), Jsonb(EXAM_FACTS)),
            ).fetchone()
            is None
        ):
            raise ValueError("Examine the source in the final dungeon room first.")
        _idle(db, owner["id"], store.now())
        packets = _settle(db, store, owner, REPORT, REPORT_FACTS)
        packets.extend(_grant_orb(db, owner))
        return packets, [
            "The source report is complete. Use the Canyon orb at its generator."
        ]
    if EXAM in objectives:
        return [], [f"Use {COMMAND} report to file the source examination."]
    if {11308, 11309} <= objectives:
        return [], [
            "Defeat the final Canyon guardian and examine the source beside the far exit."
        ]
    return [], [
        f"Use {COMMAND} pay to give the camp two Primount Tails and fifty Ogrest Tears."
    ]


def _examine(db, store, owner, order, journal, generation):
    objectives = set(journal["objectives"])
    if EXAM in objectives:
        return [], [f"Return to the camp and use {COMMAND} report."]
    if QUEST not in journal["running"] or WIN not in objectives:
        raise ValueError("Defeat the final guardian for your Canyon assignment first.")
    if order != "examine":
        return [], [f"Use {COMMAND} examine here to examine the Wakfu source."]
    _idle(db, owner["id"], store.now())
    victory = _final_victory(db, owner, generation)
    if victory is None:
        raise ValueError("Examine the source in your own completed Canyon dungeon.")
    packets = _settle(
        db,
        store,
        owner,
        EXAM,
        {
            **EXAM_FACTS,
            "instance_id": owner["instance_id"],
            "fight_id": victory["fight_id"],
        },
    )
    return packets, [f"Source examined. Return to the camp and use {COMMAND} report."]


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    parts = text.lower().split()
    if (
        parts[:2] != COMMAND.split()
        or len(parts) > 3
        or (len(parts) == 3 and parts[2] not in ("start", "pay", "examine", "report"))
    ):
        raise ValueError(f"Use {COMMAND} to see the next Canyon expedition step.")
    order = parts[2] if len(parts) == 3 else None
    position_hint = (
        "Visit the Canyon camp or stand by the far exit inside the completed dungeon."
    )
    if not loaded or blocked or not _at_station(character):
        raise ValueError(position_hint)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _at_station(owner) or any(
            owner[key] != character[key]
            for key in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError(position_hint)
        journal = storage.load_locked(db, owner["id"])
        if owner["map_id"] == DUNGEON_MAP:
            return _examine(db, store, owner, order, journal, generation)
        return _camp(db, store, owner, order, journal)
