"""Authorize the exact weekly owner exit from D150's native annex."""

from . import recurring_missions, red_eyes, storage, wire

FIELD = "red_eyes_weekly_annex_exit"
ROUTE = "native_dungeon_150"
MAP = 296
SOURCE = 31459
DESTINATION_ID = 647
DESTINATION = dict(map_id=1210, x=45, y=-103, z=-39)
APPROACH = (16, -64, 1)
SOURCE_SHA256 = "618b19009e72915bc1d450d0a17c74a539df501b65a7732b15016f11a50e7e62"
BINDING = dict(
    source_id=SOURCE,
    room_order=4,
    destination=DESTINATION,
    destination_id=DESTINATION_ID,
    native_approach_cells=[list(APPROACH)],
)
FOREIGN_BINDING = dict(
    source_id=SOURCE,
    source_sha256=SOURCE_SHA256,
    destination_id=DESTINATION_ID,
    destination=DESTINATION,
)


def configured(topology):
    """Validate exactly the existing world object and terminal room."""
    if FIELD not in topology:
        return False
    from wakfu_server.dungeon_native_flow import MIXED_POLICY

    if (
        topology[FIELD] != dict(quest=red_eyes.QUEST, objective=red_eyes.CLUE)
        or topology["asset_map_id"] != MAP
        or topology["policy"] != MIXED_POLICY
        or len(topology["rooms"]) != 4
        or topology["rooms"][-1]["order"] != 4
        or list(APPROACH) not in topology["rooms"][-1]["cells"]
        or [
            row
            for row in topology.get("physical_exit_objects", ())
            if row["source_id"] == SOURCE
        ]
        != [BINDING]
        or topology.get("native_foreign_exterior_policy", {}).get("bindings")
        != [FOREIGN_BINDING]
    ):
        raise ValueError("Invalid weekly Red Eyes annex configuration")
    return True


def _key(week):
    return f"red-eyes:{week}:passage"


def current_passage(db, store, character):
    if not red_eyes.enabled(db):
        return None
    now_ms = int(store.now().timestamp() * 1000)
    week = red_eyes.current_week(now_ms)
    owner = character["id"]
    row = db.execute(
        "SELECT e.payload FROM character_recurring_mission_cycles c "
        "JOIN character_achievement_events e USING(character_id) "
        "WHERE c.character_id=%s AND c.definition_id=%s AND c.cycle_index=%s "
        "AND c.completed_at_ms IS NULL AND e.event_key=%s",
        (owner, red_eyes.QUEST, week, _key(week)),
    ).fetchone()
    if row is None:
        return None
    passage = row["payload"]
    if (
        passage.get("kind") != "red_eyes_native_annex_exit"
        or passage.get("owner") != owner
        or passage.get("account_id") != character["account_id"]
        or passage.get("week") != week
        or passage.get("destination") != DESTINATION
    ):
        return None
    return passage


def annex_exited(db, store, character, instance_id):
    """Record the verified physical annex exit in its existing transaction."""
    if not red_eyes.enabled(db):
        raise ValueError("The Red Eyes annex is unavailable")
    clue = red_eyes.current_clue(db, store, character, instance_id=instance_id)
    if clue is None:
        raise ValueError("This exit requires your current Red Eyes clue")
    owner, week = clue["owner"], clue["week"]
    before = storage.load_locked(db, owner)
    if red_eyes.CLUE not in before["objectives"]:
        raise ValueError("The current Red Eyes clue is incomplete")
    native = red_eyes.definition(db)
    now_ms = int(store.now().timestamp() * 1000)
    after, rewards, changed = recurring_missions.finish(
        before,
        native,
        red_eyes.PASSAGE,
        now_ms=now_ms,
        accepted_cycle=week,
        policy=red_eyes.POLICY,
    )
    if not changed:
        existing = current_passage(db, store, character)
        if existing is None:
            raise ValueError("Red Eyes passage has no matching weekly exit")
        return []
    if rewards or not storage.record_event(
        db,
        owner,
        _key(week),
        dict(
            kind="red_eyes_native_annex_exit",
            owner=owner,
            account_id=character["account_id"],
            week=week,
            instance_id=instance_id,
            fight_id=clue["fight_id"],
            destination=DESTINATION,
        ),
    ):
        raise ValueError("Red Eyes passage conflicts with its weekly receipt")
    storage.store(db, owner, after)
    return wire.changes(
        owner,
        before,
        after,
        [red_eyes.PASSAGE],
        [],
        now_ms,
        definitions={red_eyes.QUEST: native},
    )


def unlock_packet(db, store, character, topology, *, completed):
    """Publish the native object only to the qualifying selected owner."""
    if (
        not completed
        or not configured(topology)
        or not red_eyes.enabled(db)
        or character.get("map_id") != MAP
        or character.get("instance_id", 0) <= 0
        or red_eyes.current_clue(
            db, store, character, instance_id=character["instance_id"]
        )
        is None
    ):
        return None
    from wakfu_server import dungeon_object_states, generic_transports

    return dungeon_object_states.state_packet(
        generic_transports.source(MAP, SOURCE),
        map_id=MAP,
        instance_id=character["instance_id"],
        visible=True,
        usable=True,
    )


def terminal_unlocks(db, store, instance_id, topology):
    """Return qualified player IDs with the separately routed unlock packet."""
    if not configured(topology):
        return ()
    active = db.execute(
        "SELECT c.id,c.account_id,c.map_id,c.instance_id "
        "FROM dungeon_instance_members m JOIN characters c ON c.id=m.character_id "
        "WHERE m.instance_id=%s AND m.status='active' ORDER BY c.id",
        (instance_id,),
    ).fetchall()
    return tuple(
        (character["id"], packet)
        for character in active
        if (packet := unlock_packet(db, store, character, topology, completed=True))
        is not None
    )
