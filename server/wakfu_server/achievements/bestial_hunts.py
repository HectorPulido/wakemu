"""Optional local Bestial hunt selector using native 2025 dates and habitats.

The dates, NPC offer, families and rewards are installed data. Sequential
rotation from the first season day is a local rule. The provider remains
dormant without explicit publication and is closed outside the 2025 season.
"""

import struct

from wakfu_server.combat_inventory_date_conditions import calendar_milliseconds

from . import recurring_missions, rewards, storage, wire

SETTING = "local_bestial_hunts_v1"
POLICY = "archived_bestial_public_family_rotation_v1"
CYCLE_POLICY = "fixed_native_anchor_v1"
ANCHOR, PERIOD = 1729850400000, 86400
FIRST_MS = calendar_milliseconds((29, 7, 2025, 10, 0, 0))
LAST_MS = calendar_milliseconds((28, 10, 2025, 10, 0, 0))
WINDOW = "(IsAfter(29,07,2025,10,00,00) and IsBefore(28,10,2025,10,00,00))"
FIRST_QUEST, LAST_QUEST = 5514, 5544
PASCAL, ACTION, NODE, CHOICE = 5773, 1391, 6874, 14898
OFFER = (PASCAL, ACTION, NODE, CHOICE)

# In quest order: installed ordinary family, public map and native regions.
HABITATS = (
    (68, 527, (75801, 76101)),
    (79, 527, (75601,)),
    (219, 1134, (79101,)),
    (582, 711, (63401,)),
    (884, 1118, (78601,)),
    (882, 1118, (78601,)),
    (334, 1135, (80901,)),
    (391, 323, (56401,)),
    (739, 943, (69601,)),
    (289, 1136, (84501,)),
    (101, 1136, (84401,)),
    (1037, 1264, (89301,)),
    (508, 504, (60601,)),
    (511, 507, (60701,)),
    (316, 1208, (84101,)),
    (875, 1120, (80601,)),
    (546, 1384, (93301,)),
    (553, 1384, (93901,)),
    (811, 999, (82201,)),
    (1039, 1264, (89701,)),
    (866, 1122, (80001,)),
    (867, 1124, (81001,)),
    (1031, 1252, (88801,)),
    (1062, 1276, (90001,)),
    (1059, 1276, (89901,)),
    (1067, 1295, (90701,)),
    (1068, 1297, (90801,)),
    (1104, 1368, (92901,)),
    (1144, 1401, (94201,)),
    (1143, 1401, (94301,)),
    (1142, 1401, (94401,)),
)


def selected(now_ms):
    if type(now_ms) is not int or not FIRST_MS < now_ms < LAST_MS:
        return None
    cycle = (now_ms - ANCHOR) // (PERIOD * 1000)
    first_cycle = (FIRST_MS - ANCHOR) // (PERIOD * 1000)
    offset = (cycle - first_cycle) % len(HABITATS)
    return FIRST_QUEST + offset, cycle


def _definition(db, quest_id, revision):
    row = db.execute(
        "SELECT data->'native' AS definition FROM native_quest_metadata_definitions "
        "WHERE revision=%s AND definition_id=%s",
        (revision, quest_id),
    ).fetchone()
    if row is None:
        raise ValueError("Missing Bestial hunt definition")
    definition = row["definition"]
    offset = quest_id - FIRST_QUEST
    objective = 11414 + offset
    reward = 10291 + offset
    if (
        definition.get("d") != quest_id
        or definition.get("native_class") != "aJM"
        or definition.get("cjG") != 945
        or definition.get("aHe") != WINDOW
        or definition.get("cjI") != f"GetRealLevel() >= 10 and {WINDOW}"
        or (definition.get("cjT"), definition.get("cjU")) != (ANCHOR, PERIOD)
        or definition.get("cjN") is not True
        or definition.get("aqb") is not False
        or definition.get("cjJ")
        != [
            dict(
                d=objective,
                ckb=True,
                ckc="",
                ckd=[],
                cke="",
                ckf=[],
                native_class="aJN",
            )
        ]
        or definition.get("cjK")
        != [dict(d=reward, aeV=5, ckk=False, ckl=[32580, 10], native_class="aJP")]
    ):
        raise ValueError("The installed Bestial hunt definition changed")
    return definition


def _publication(db):
    import re

    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    if row is None:
        return None
    value = row["value"]
    if (
        not isinstance(value, dict)
        or set(value) != {"policy", "revision"}
        or value["policy"] != POLICY
        or not isinstance(value["revision"], str)
        or not re.fullmatch(r"[a-f0-9]{64}", value["revision"])
    ):
        raise ValueError("Invalid Bestial hunt publication")
    return value["revision"]


def _period(db, owner):
    rows = db.execute(
        "SELECT definition_id,cycle_index,accepted_at_ms,completed_at_ms "
        "FROM character_recurring_mission_cycles WHERE character_id=%s "
        "AND definition_id BETWEEN %s AND %s ORDER BY cycle_index DESC LIMIT 2",
        (owner, FIRST_QUEST, LAST_QUEST),
    ).fetchall()
    if len(rows) == 2 and rows[0]["cycle_index"] == rows[1]["cycle_index"]:
        raise ValueError("Two Bestial hunts share one calendar period")
    return rows[0] if rows else None


def _fact(quest_id, cycle):
    family, map_id, regions = HABITATS[quest_id - FIRST_QUEST]
    return dict(
        kind=POLICY,
        definition_id=quest_id,
        cycle=cycle,
        source_reference=PASCAL,
        action_id=ACTION,
        node_id=NODE,
        choice_id=CHOICE,
        family_id=family,
        map_id=map_id,
        region_ids=list(regions),
    )


def _acceptance_key(cycle):
    return f"local-bestial-hunt:{cycle}:accept"


def _acceptance(db, owner, fact):
    row = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (owner, _acceptance_key(fact["cycle"])),
    ).fetchone()
    if (
        row is None
        or row["payload"].get("owner") != owner
        or any(row["payload"].get(key) != value for key, value in fact.items())
    ):
        raise ValueError("Missing Bestial hunt admission receipt")


def accept(
    db,
    store,
    account_id,
    generation,
    character_id,
    session,
    *,
    action_id,
    node_id,
    choice_id,
):
    """Accept through the future server-authenticated same-owner Pascal dialogue.

    Its opener must set ``bestial_action_id`` only after authenticating action
    1391. The caller owns closing or transitioning the dialogue and the commit.
    """
    from wakfu_server import bestial_dialogue, npc_world

    if (
        (action_id, node_id, choice_id) != OFFER[1:]
        or getattr(session, "bestial_action_id", None) != ACTION
        or session.node_id != NODE
        or (NODE, CHOICE) not in session.graph
        or not session.authorize_speaker(session.speaker_id, NODE)
    ):
        raise ValueError("An offered Bestial hunt reply is required")
    choices = session.nodes[NODE]["choices"]
    choice = next((choice for choice in choices if choice["id"] == CHOICE), None)
    if choice is None or choice["type"] != 5 or not session.authorize_choice(choice):
        raise ValueError("Pascal did not offer the Bestial hunt")
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
    store.lock_character(db, account_id, generation, character_id, selected=True)
    character = store.character(account_id, character_id, db)
    if session.speaker_id != bestial_dialogue.PASCAL:
        raise ValueError("An offered Bestial hunt reply from Pascal is required")
    actor = bestial_dialogue.LOCAL[session.speaker_id]
    if (
        character is None
        or character["level"] < 10
        or character["hp"] <= 0
        or not npc_world.nearby(character, actor)
    ):
        raise ValueError("An eligible owner must speak to Pascal Liko in Astrub")
    now_ms = int(store.now().timestamp() * 1000)
    current, revision = selected(now_ms), _publication(db)
    if current is None or revision is None:
        raise ValueError("The Bestial hunt season is unavailable")
    quest_id, cycle = current
    before = storage.load_locked(db, character_id)
    if 11403 not in before["objectives"]:
        raise ValueError(
            "Finish Pascal Liko's introduction before accepting a Bestial hunt"
        )
    previous = _period(db, character_id)
    baseline = before
    packets = []
    if previous is not None:
        old_id, old_cycle = previous["definition_id"], previous["cycle_index"]
        _acceptance(db, character_id, _fact(old_id, old_cycle))
        if old_cycle == cycle and old_id == quest_id:
            return []
        if old_cycle >= cycle:
            raise ValueError(
                "Bestial hunt selection conflicts with the existing period"
            )
        baseline = recurring_missions.reset(before, _definition(db, old_id, revision))
        packets.append((13205, struct.pack(">qi", character_id, old_id)))
    if any(FIRST_QUEST <= identity <= LAST_QUEST for identity in baseline["running"]):
        raise ValueError("An existing Bestial hunt lacks period authority")
    definition = _definition(db, quest_id, revision)
    after, _, _ = recurring_missions.begin(
        baseline, definition, now_ms=now_ms, previous_cycle=None, policy=CYCLE_POLICY
    )
    fact = _fact(quest_id, cycle) | {
        "actor_id": session.speaker_id,
        "owner": character_id,
    }
    if not storage.record_event(db, character_id, _acceptance_key(cycle), fact):
        raise ValueError("Bestial hunt admission receipt has no current period")
    db.execute(
        "INSERT INTO character_recurring_mission_cycles "
        "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES(%s,%s,%s,%s)",
        (character_id, quest_id, cycle, now_ms),
    )
    storage.store(db, character_id, after)
    return packets + wire.changes(
        character_id,
        baseline,
        after,
        [],
        [],
        now_ms,
        definitions={quest_id: definition},
    )


def settle(
    db, store, character, fight, original_monsters, defeated_monsters, source_scene
):
    """Settle one originally admitted public-family victory in the current period."""
    now_ms = int(store.now().timestamp() * 1000)
    current = selected(now_ms)
    if current is None or not isinstance(source_scene, dict):
        return []
    quest_id, cycle = current
    family, map_id, regions = HABITATS[quest_id - FIRST_QUEST]
    if (source_scene.get("map_id"), source_scene.get("instance_id")) != (map_id, 0):
        return []
    revision = _publication(db)
    if revision is None:
        return []
    from wakfu_server import monsters
    from wakfu_server.objectives.environmental_gameplay import _native_region

    from .scoped_combat_missions import _admitted_world_roster
    from .service import _event, _owner, drain_rewards

    owner = character["id"]
    _owner(db, character)
    period = _period(db, owner)
    if (
        period is None
        or (period["definition_id"], period["cycle_index"]) != current
        or period["completed_at_ms"] is not None
    ):
        return []
    _acceptance(db, owner, _fact(quest_id, cycle))
    admission_regions = source_scene.get("admission_regions")
    if (
        not isinstance(admission_regions, dict)
        or admission_regions.get(character["account_id"]) not in regions
    ):
        return []
    roster = _admitted_world_roster(
        db, character, fight.id, original_monsters, source_scene
    )
    if not roster:
        return []
    event = _event(db, character, fight, defeated_monsters)
    retained = db.execute(
        "SELECT a.payload,f.created_at FROM character_achievement_events a JOIN combat_fights f ON f.id=%s "
        "WHERE a.character_id=%s AND a.event_key=%s",
        (fight.id, owner, f"fight:{fight.id}"),
    ).fetchone()
    if (
        retained is None
        or retained["payload"] != event
        or int(retained["created_at"].timestamp() * 1000) < period["accepted_at_ms"]
        or event["completed_dungeon_id"] is not None
    ):
        return []
    defeated = {tuple(pair) for pair in event["original_monsters"]}
    matching = [
        member["id"]
        for member in roster
        if (member["id"], member["ref"]) in defeated
        and monsters.reference(member["ref"])["family_id"] == family
        and _native_region(map_id, member) in regions
    ]
    if not matching:
        return []
    definition = _definition(db, quest_id, revision)
    (objective,) = definition["cjJ"]
    before = storage.load_locked(db, owner)
    after, claims, changed = recurring_missions.finish(
        before,
        definition,
        objective["d"],
        now_ms=now_ms,
        accepted_cycle=cycle,
        policy=CYCLE_POLICY,
    )
    if not changed or not storage.record_event(
        db,
        owner,
        f"local-bestial-hunt:{cycle}:win",
        dict(
            _fact(quest_id, cycle),
            fight_id=fight.id,
            original_actor_ids=sorted(matching),
        ),
    ):
        raise ValueError("Bestial hunt victory has no matching progress")
    for reward in claims:
        rewards.validate(reward)
        if not storage.claim_reward(
            db, owner, quest_id, f"cycle:{cycle}", reward["d"], reward
        ):
            raise ValueError(
                "Bestial hunt reward already exists without completed progress"
            )
    updated = db.execute(
        "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
        "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s AND completed_at_ms IS NULL",
        (now_ms, owner, quest_id, cycle),
    )
    if updated.rowcount != 1:
        raise ValueError("Bestial hunt lost its active period")
    storage.store(db, owner, after)
    from . import bestial_cuisine

    return (
        wire.changes(
            owner,
            before,
            after,
            [objective["d"]],
            [quest_id],
            now_ms,
            definitions={quest_id: definition},
        )
        + drain_rewards(db, store, character)
        + bestial_cuisine.hunt_completed(
            db, store, character, now_ms, revision, cycle, fight.id
        )
    )
