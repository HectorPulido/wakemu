"""Finite native achievement awards from authenticated final dungeon outcomes.

These are native aqb=true achievements, not visible mission-toolkit quests.
Original earning criteria and rewards remain unchanged. The ordinary
achievement engine and durable outbox settle the qualified objective once.
"""

from functools import lru_cache
import json
from pathlib import Path
import struct

SOURCE = (
    Path(__file__).with_name("dungeon_achievement_profiles")
    / "whisper-hushquarters693.json"
)
MOON_SOURCE = SOURCE.with_name("moon-apprentice2859.json")
RUSHU_SOURCE = SOURCE.with_name("rushu-apprentice4932.json")
WAGNAR_SOURCE = SOURCE.with_name("wagnarstein2650.json")


@lru_cache(maxsize=2)
def source(path=SOURCE):
    document = json.loads(path.read_text())
    if (
        set(document)
        != {
            "schema",
            "id",
            "native_metadata_revision",
            "definition",
            "objective_id",
            "proof",
            "provenance",
        }
        or document["schema"] != "native-dungeon-achievement-v1"
        or not document["provenance"]
    ):
        raise ValueError("Invalid native dungeon achievement binding")
    definition = document["definition"]
    if (
        definition.get("native_class") != "aJM"
        or definition.get("aqb") is not True
        or len(definition.get("cjJ", ())) != 1
        or definition["cjJ"][0]["d"] != document["objective_id"]
        or definition["cjJ"][0].get("ckf")
    ):
        raise ValueError("Native dungeon achievement differs from its finite objective")
    return document


@lru_cache(maxsize=1)
def moon_source():
    return _counter_source(
        MOON_SOURCE,
        2859,
        5757,
        599,
        'GetAchievementVariable("nbBUFoulMoonKill")>=1',
        532,
    )


@lru_cache(maxsize=1)
def rushu_source():
    return _counter_source(
        RUSHU_SOURCE,
        4932,
        10172,
        739,
        'GetAchievementVariable("nbBURushuKill") >= 1',
        742,
    )


def _counter_source(
    path, achievement_id, objective_id, condition_id, criterion, variable_id
):
    document = json.loads(path.read_text())
    definition = document["definition"]
    (objective,) = definition["cjJ"]
    if (
        document["schema"] != "native-dungeon-achievement-v1"
        or definition["d"] != achievement_id
        or definition["aqb"] is not True
        or document["objective_id"] != objective["d"]
        or objective["d"] != objective_id
        or objective["ckf"]
        != [
            {
                "d": condition_id,
                "ckm": criterion,
                "ckn": [variable_id],
                "native_class": "aJQ",
            }
        ]
    ):
        raise ValueError("Dungeon achievement differs from its native counter")
    return document


def _singleton_outcome(db, character, event, fight, proof, *, entry, level):
    if (
        fight is None
        or fight.id != event["fight_id"]
        or character.get("map_id") != proof["map_id"]
        or tuple(event.get("original_breeds", ())) != tuple(proof["boss_references"])
    ):
        return False
    administrative_outcomes = [
        row for row in fight.events if row.get("kind") == "administrative_outcome"
    ]
    if administrative_outcomes:
        from wakfu_server.combat_test_commands import (
            winning_team_administrative_victory,
        )

        if not winning_team_administrative_victory(fight):
            return False
    row = _owned_final(db, character, event, proof, entry)
    if row is None or len(row["rooms"]) != proof["minimum_rooms"]:
        return False
    roster = row["rooms"][-1]["monsters"]
    return len(roster) == 1 and roster[0] == {
        "ref_id": proof["boss_references"][0],
        "count": 1,
        "role": "boss",
        "min_level": level,
        "max_level": level,
    }


def _owned_final(db, character, event, proof, entry):
    return db.execute(
        "SELECT r.rooms FROM dungeon_room_encounters e "
        "JOIN dungeon_room_runs r USING(instance_id) "
        "JOIN dungeon_instances i USING(instance_id) "
        "JOIN dungeon_instance_members m ON m.instance_id=i.instance_id AND m.party_id=i.party_id "
        "WHERE e.fight_id=%s AND i.instance_id=%s AND m.character_id=%s "
        "AND i.context_route_key=%s "
        "AND i.definition_id=%s AND i.template_id=%s AND i.start_map_id=%s "
        "AND i.entry_map_id=%s AND i.entry_object_id=%s AND i.entry_destination_id=%s "
        "AND e.encounter_scope='main' AND e.status='victory' AND r.status='completed' "
        "AND e.room_order=jsonb_array_length(r.rooms) "
        'AND e.result @> \'{"victory":true,"completed":true}\'::jsonb',
        (
            event["fight_id"],
            character.get("instance_id"),
            character["id"],
            f"native_dungeon_{proof['dungeon_definition_id']}",
            proof["dungeon_definition_id"],
            proof["template_id"],
            proof["map_id"],
            *entry,
        ),
    ).fetchone()


def settle(db, store, character, event, *, fight=None):
    from . import mission_toolkit
    from wakfu_server import simultaneous_party_pads

    if event.get("completed_dungeon_id") == 135:
        from . import shadofang_achievements

        return shadofang_achievements.settle(db, store, character, event, fight)

    if event.get("completed_dungeon_id") == 49:
        document = source(WAGNAR_SOURCE)
        proof = document["proof"]
        (boss,) = proof["boss_references"]
        if (
            fight is None
            or fight.id != event["fight_id"]
            or character.get("map_id") != proof["map_id"]
            or event.get("original_breeds", ()).count(boss) != 1
        ):
            return []
        entry = (
            proof["entry_map_id"],
            proof["entry_object_id"],
            proof["entry_destination_id"],
        )
        final = _owned_final(db, character, event, proof, entry)
        if final is None or not any(
            monster["ref_id"] == boss
            and monster["count"] == 1
            and monster["role"] == "boss"
            for monster in final["rooms"][-1]["monsters"]
        ):
            return []
        return _award(
            db,
            store,
            character,
            event,
            document,
            [],
            extra_eligibility=document["definition"]["aHe"],
        )

    if event.get("completed_dungeon_id") == 111:
        document = moon_source()
        if not _singleton_outcome(
            db,
            character,
            event,
            fight,
            document["proof"],
            entry=(999, 26474, 2468),
            level=185,
        ):
            return []
        return _award(db, store, character, event, document, [], variable_id=532)

    if event.get("completed_dungeon_id") == 181:
        document = rushu_source()
        if not _singleton_outcome(
            db,
            character,
            event,
            fight,
            document["proof"],
            entry=(1342, 33257, 4489),
            level=230,
        ):
            return []
        return _award(
            db,
            store,
            character,
            event,
            document,
            [],
            variable_id=742,
            extra_eligibility=document["definition"]["aHe"],
        )

    document = source()
    proof = document["proof"]
    if event.get("completed_dungeon_id") != proof["dungeon_definition_id"] or not set(
        proof["boss_references"]
    ) <= set(event.get("original_breeds", ())):
        return []
    # Publication of the complete physical party-pad block enables its real
    # dungeon-achievement dependency too; installing code alone activates none.
    pad_profile = simultaneous_party_pads.source()
    if not simultaneous_party_pads._enabled(db, pad_profile):
        return []
    outcome = simultaneous_party_pads.king_outcome(
        db, proof, character.get("instance_id", 0)
    )
    if outcome is None or outcome["fight_id"] != event["fight_id"]:
        return []
    packets = mission_toolkit.settle(
        db,
        store,
        character,
        token=f"owned-dungeon-boss:{event['fight_id']}",
        kind="owned_dungeon_boss_completed",
        reference=proof["dungeon_definition_id"],
    )
    if (13832, struct.pack(">qi", character["id"], 10056)) in packets:
        from . import storage
        from wakfu_server.ecology_feedback import information

        if 10057 not in storage.load_locked(db, character["id"])["objectives"]:
            packets.append(
                information(
                    "Stay in the chamber. Put one player on each elemental pad and perform "
                    "Airwhisp, Waterwhisp, Firewhisp, and Earthwhisp at the same time."
                )
            )
    return _award(db, store, character, event, document, packets)


def _award(
    db,
    store,
    character,
    event,
    document,
    packets,
    *,
    variable_id=None,
    extra_eligibility="",
):
    from . import engine, mission_toolkit, rewards, storage, wire, service
    from . import native_effective_eligibility
    from wakfu_server import dungeon_criteria, dungeon_achievement_authority

    definition, proof = document["definition"], document["proof"]
    raw = db.execute(
        "SELECT data FROM native_quest_metadata_definitions WHERE revision=%s AND definition_id=%s",
        (document["native_metadata_revision"], definition["d"]),
    ).fetchone()
    if raw is None or raw["data"]["native"] != definition:
        raise ValueError("Dungeon achievement differs from imported native definition")
    before = storage.load_locked(db, character["id"])
    if definition["d"] in before["completed"]:
        return packets
    now_ms = int(store.clock() * 1000)
    queries = dungeon_achievement_authority.queries_from_state(before, now_ms=now_ms)
    objective = definition["cjJ"][0]
    if not all(
        dungeon_criteria.evaluate(
            store, criterion, character=character, queries=queries
        )
        for criterion in (
            # Individual matches may also enforce a reviewed journal gate.
            native_effective_eligibility.criterion(definition),
            extra_eligibility,
            objective["ckc"],
            objective["cke"],
        )
    ):
        return packets
    token = f"native-dungeon-achievement:{definition['d']}:{event['fight_id']}"
    if not storage.record_event(
        db,
        character["id"],
        token,
        dict(
            achievement_id=definition["d"],
            objective_id=document["objective_id"],
            dungeon_id=proof["dungeon_definition_id"],
            fight_id=event["fight_id"],
        ),
    ):
        return packets
    selector = {"dungeon_id": proof["dungeon_definition_id"]}
    breed_variables = {}
    if variable_id is not None:
        selector = dict(variable_id=variable_id, operator=">=", threshold=1)
        breed_variables = {proof["boss_references"][0]: variable_id}
    rule = dict(
        definition_id=definition["d"],
        prerequisites=[],
        objectives=[dict(objective_id=document["objective_id"], **selector)],
        rewards=definition["cjK"],
    )
    after, intents, objectives, completed = engine.advance(
        before,
        event,
        {"definitions": {definition["d"]: rule}, "breed_variables": breed_variables},
        now_ms=now_ms,
    )
    for identity, reward in intents:
        rewards.validate(reward)
        storage.claim_reward(db, character["id"], identity, "once", reward["d"], reward)
    storage.store(db, character["id"], after)
    packets.extend(
        wire.changes(character["id"], before, after, objectives, completed, now_ms)
    )
    if variable_id is not None:
        packets.extend(
            mission_toolkit.settle_completions(db, store, character, completed)
        )
    return [*packets, *service.drain_rewards(db, store, character)]
