"""Run the original paid Aguabrial intervention on its native Zinit finals."""

from collections import Counter
from functools import lru_cache
from hashlib import sha256
from struct import unpack, unpack_from

from psycopg.types.json import Jsonb

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.combat_test_commands import winning_team_administrative_victory

QUEST = 4829
OBJECTIVE = 9985
BREED = 5165
PROFILES = {
    1130: (126, 32429),
    1131: (127, 32430),
    1132: (129, 32431),
    1133: (128, 32432),
}
EVENT_KIND = "aguabrial_intervention_final"


def request(map_id, body):
    if map_id not in PROFILES or len(body) != 12:
        return False
    identity, action, parameter = unpack(">qHH", body)
    return (identity, action, parameter) == (PROFILES[map_id][1], 1, 0)


@lru_cache(maxsize=len(PROFILES))
def approaches(map_id):
    from wakfu_server import world_static
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns
    from wakfu_server.native_interaction_approaches import native_interaction_approaches

    source = next(
        row for row in world_static.objects(map_id) if row["id"] == PROFILES[map_id][1]
    )
    raw = bytes.fromhex(source["payload_hex"])
    length = unpack_from(">i", raw, 33)[0]
    if (
        source["type"] != "GenericActivableInteractiveElement"
        or raw[37 : 37 + length] != b"1432"
    ):
        raise ValueError("Intervention stele lost its native descriptor")
    return native_interaction_approaches(
        published_geometry(map_id),
        [int(source[key]) for key in "xyz"],
        direction=raw[30],
        approach_mask=unpack_from(">H", raw, 31)[0],
        physical_columns=NativeSnColumns.from_published(map_id),
        center_allowed=False,
    )


def _event_key(instance):
    return f"aguabrial-intervention-selected:{instance}"


def _expected(room):
    expected = Counter()
    for monster in room["monsters"]:
        expected[monster["ref_id"]] += monster["count"]
    return expected


def _paid(db, instance):
    return db.execute(
        "SELECT payload FROM character_achievement_events WHERE event_key=%s",
        (_event_key(instance),),
    ).fetchone()


def _selection(instance, map_id, order, group_id, actor, difficulty):
    dungeon, object_id = PROFILES[map_id]
    return dict(
        instance=instance,
        dungeon=dungeon,
        map_id=map_id,
        object_id=object_id,
        room=order,
        group_id=group_id,
        actor=actor,
        item=27922,
        stasis=difficulty["stasis_level"],
        effective_max=difficulty["competitive_max_level"],
    )


def paid_final_addition(db, encounter, group, room):
    """Verify the leader's paid addition against this fight's frozen difficulty."""
    instance, map_id = encounter["instance_id"], encounter["start_map_id"]
    dungeon = encounter["definition_id"]
    added = [m["id"] for m in group["members"] if m["ref"] == BREED]
    if (
        map_id not in PROFILES
        or PROFILES[map_id][0] != dungeon
        or encounter["context_route_key"] != f"native_dungeon_{dungeon}"
        or len(added) != 1
        or room["order"] != encounter["room_order"]
        or Counter(m["ref"] for m in group["members"])
        != _expected(room) + Counter({BREED: 1})
    ):
        return False
    rows = db.execute(
        "SELECT e.payload,e.signature,d.snapshot FROM dungeon_instance_members m "
        "JOIN character_achievement_events e ON e.character_id=m.character_id AND e.event_key=%s "
        "JOIN dungeon_encounter_difficulties d ON d.instance_id=m.instance_id AND d.fight_id=%s "
        "WHERE m.instance_id=%s AND m.party_id=%s AND m.role='leader'",
        (_event_key(instance), encounter["fight_id"], instance, encounter["party_id"]),
    ).fetchall()
    if len(rows) != 1:
        return False
    row = rows[0]
    difficulty = row["snapshot"]
    # Reducing Stasis between encounters is allowed. Both selections still
    # need to qualify and the competitive build cap cannot change.
    stasis = row["payload"].get("stasis")
    if (
        difficulty.get("instance_id") != instance
        or difficulty.get("competitive") is not True
        or type(stasis) is not int
        or type(difficulty.get("stasis_level")) is not int
        or not 2 <= difficulty["stasis_level"] <= stasis <= 10
        or type(difficulty.get("competitive_max_level")) is not int
        or difficulty["competitive_max_level"] <= 0
    ):
        return False
    expected = _selection(
        instance,
        map_id,
        room["order"],
        group["group_id"],
        added[0],
        dict(difficulty, stasis_level=stasis),
    )
    return (
        row["payload"] == expected
        and row["signature"] == sha256(storage._json(expected).encode()).hexdigest()
    )


def activate(db, store, character, body):
    """Freeze one original added actor on the exact unengaged native final."""
    from wakfu_server import dungeon_difficulty, dungeon_runtime, dungeon_stele
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_geometry import published_geometry, reachable
    from wakfu_server.combat_placement_footprints import covered_cells
    from wakfu_server.dungeon_monster_admission import current_policy, require
    from wakfu_server.monsters import owned_instance, reference
    from wakfu_server.npc_actor_identity import allocate_block
    from wakfu_server.simple_item_actions import _idle

    owner, account, map_id, instance = (
        character[key] for key in ("id", "account_id", "map_id", "instance_id")
    )
    if (
        not instance
        or not request(map_id, body)
        or tuple(character[key] for key in "xyz") not in approaches(map_id)
    ):
        raise ValueError("Use the original intervention stele from its native approach")
    _idle(db, owner, store.now())
    dungeon = PROFILES[map_id][0]
    run = db.execute(
        "SELECT r.*,i.status AS instance_status,i.definition_id,i.context_route_key "
        "FROM dungeon_room_runs r JOIN dungeon_instances i USING(instance_id) "
        "WHERE r.instance_id=%s FOR UPDATE OF r,i",
        (instance,),
    ).fetchone()
    if (
        run is None
        or run["status"] != "active"
        or run["instance_status"] != "active"
        or run["definition_id"] != dungeon
        or run["context_route_key"] != f"native_dungeon_{dungeon}"
        or run["current_room"] != len(run["rooms"])
    ):
        raise ValueError("Aguabrial intervention requires this active Zinit final")
    leader = db.execute(
        "SELECT 1 FROM dungeon_instance_members m JOIN player_parties t ON t.id=m.party_id "
        "JOIN player_party_members p ON p.party_id=t.id AND p.character_id=m.character_id "
        "LEFT JOIN account_hero_rosters h ON h.account_id=%s "
        "WHERE m.instance_id=%s AND m.character_id=%s AND m.status='active' "
        "AND m.role='leader' AND t.leader_id=m.character_id AND (h.leader_id IS NULL OR h.leader_id=m.character_id)",
        (account, instance, owner),
    ).fetchone()
    difficulty = dungeon_difficulty.selection(db, instance)
    if (
        not leader
        or difficulty["stasis_level"] < 2
        or difficulty["competitive_max_level"] <= 0
    ):
        raise ValueError(
            "Intervention needs the active leader at Stasis 2 or higher in competitive mode"
        )
    previous = _paid(db, instance)
    if previous is not None:
        return [], None
    order = run["current_room"]
    if db.execute(
        "SELECT 1 FROM dungeon_room_encounters WHERE instance_id=%s AND (status='active' OR room_order=%s)",
        (instance, order),
    ).fetchone():
        raise ValueError("Intervention must be selected before the final fight")
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
        (f"monster-population:{map_id}:{instance}",),
    )
    group = db.execute(
        "SELECT g.group_id,g.members FROM dungeon_room_spawn_receipts s JOIN combat_groups g "
        "ON g.map_id=s.asset_map_id AND g.instance_id=s.instance_id AND g.group_id=s.group_id "
        "WHERE s.instance_id=%s AND s.room_order=%s AND s.asset_map_id=%s AND g.status='available' FOR UPDATE OF g",
        (instance, order, map_id),
    ).fetchone()
    (final,) = [room for room in run["rooms"] if room["order"] == order]
    if group is None or Counter(
        actor["ref"] for actor in group["members"]
    ) != _expected(final):
        raise ValueError(
            "Intervention requires the unchanged available original final roster"
        )
    _, config = dungeon_runtime.configuration_for_instance(db, instance)
    (room,) = [row for row in config["topology"]["rooms"] if row["order"] == order]
    walkable = published_geometry(map_id)
    cells = set(map(tuple, room["cells"]))
    anchor = tuple(room["anchor"])
    reachable_cells = reachable(anchor, cells, walkable.outgoing)
    native = reference(BREED)
    require(current_policy(), BREED, 200, 200, native=native)
    profiles = native_actor_catalog()["npc_profiles"]
    centers = [tuple(actor[key] for key in "xyz") for actor in group["members"]]
    reserved = {anchor, tuple(character[key] for key in "xyz")}
    for center, actor in zip(centers, group["members"]):
        reserved.update(
            covered_cells(center, profiles[str(actor["ref"])]["physical_radius"], cells)
        )
    radius = profiles[str(BREED)]["physical_radius"]
    candidates = sorted(
        (cell for cell in reachable_cells if cell[2] == centers[0][2]),
        key=lambda cell: (
            sum(abs(left - right) for left, right in zip(cell, centers[0])),
            cell,
        ),
    )
    for target in candidates:
        try:
            footprint = covered_cells(target, radius, cells)
        except ValueError:
            continue
        if footprint.isdisjoint(reserved):
            break
    else:
        raise ValueError("Intervention has no free original final-room floor")
    monster = owned_instance(
        BREED,
        200,
        -allocate_block(db, 1),
        map_id=map_id,
        instance_id=instance,
        x=target[0],
        y=target[1],
        z=target[2],
    )
    members = [*group["members"], monster]
    packets = dungeon_stele._consume(
        db, account, owner, [([dict(kamas=0, item_reference=27922, quantity=1)], 1)]
    )
    db.execute(
        "INSERT INTO combat_group_members(map_id,instance_id,monster_id,group_id) VALUES(%s,%s,%s,%s)",
        (map_id, instance, monster["id"], group["group_id"]),
    )
    db.execute(
        "UPDATE combat_groups SET members=%s,revision=revision+1 WHERE map_id=%s AND instance_id=%s AND group_id=%s",
        (Jsonb(members), map_id, instance, group["group_id"]),
    )
    if not storage.record_event(
        db,
        owner,
        _event_key(instance),
        _selection(
            instance, map_id, order, group["group_id"], monster["id"], difficulty
        ),
    ):
        raise ValueError("Intervention selection was already recorded")
    return packets, dict(group_id=group["group_id"], members=members)


def settle(db, store, character, fight, event):
    """Credit an actual participant only after the exact paid final wins."""
    dungeon, instance = event["completed_dungeon_id"], character["instance_id"]
    map_id = character["map_id"]
    if map_id not in PROFILES or PROFILES[map_id][0] != dungeon or not instance:
        return []
    row = _paid(db, instance)
    if row is None:
        return []
    choice = row["payload"]
    if (
        (
            choice["instance"],
            choice["dungeon"],
            choice["map_id"],
            choice["object_id"],
            choice["item"],
        )
        != (instance, dungeon, map_id, PROFILES[map_id][1], 27922)
        or [item for item in event["original_monsters"] if item[1] == BREED]
        != [[choice["actor"], BREED]]
        or choice["stasis"] < 2
        or not choice["effective_max"]
    ):
        return []
    target_id = choice["actor"]
    if any(e.get("kind") == "administrative_outcome" for e in fight.events):
        target = fight.actors.get(target_id)
        if (
            not winning_team_administrative_victory(fight)
            or target is None
            or target.controlled
            or target.team == fight.winner
            or target.hp != 0
            or target_id in getattr(fight, "native_summon_registrations", {})
        ):
            return []
    elif not any(
        e.get("kind") == "death" and e.get("actor_id") == target_id
        for e in fight.events
    ):
        return []
    final = db.execute(
        "SELECT 1 FROM dungeon_room_encounters e JOIN dungeon_room_runs r USING(instance_id) "
        "JOIN dungeon_room_spawn_receipts s ON s.instance_id=e.instance_id AND s.room_order=e.room_order "
        "JOIN dungeon_encounter_difficulties d ON d.fight_id=e.fight_id AND d.instance_id=e.instance_id "
        "WHERE e.instance_id=%s AND e.fight_id=%s AND e.room_order=%s AND s.group_id=%s "
        "AND e.encounter_scope='main' AND e.status='victory' AND r.status='completed' "
        'AND e.result @> \'{"victory":true,"completed":true}\'::jsonb '
        "AND (d.snapshot->>'stasis_level')::int >= 2 AND (d.snapshot->>'competitive_max_level')::int > 0 "
        "AND e.result->'qualified' IS DISTINCT FROM 'false'::jsonb",
        (instance, fight.id, choice["room"], choice["group_id"]),
    ).fetchone()
    if final is None:
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"fight:{fight.id}",
        kind=EVENT_KIND,
        reference=OBJECTIVE,
    )


def handle(session):
    from wakfu_server.combat_monster_world import remove_message
    from wakfu_server.ecology_feedback import information

    state, runtime = session.state, session.runtime
    current = state.character
    if not request(current["map_id"], state.body):
        return False
    if (
        not state.loaded
        or session.environment_blocked()
        or state.environment_ticket is not None
    ):
        return True
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=current["id"],
        )
        try:
            with runtime.STORE.connection() as db:
                db.execute(
                    "SELECT id FROM accounts WHERE id=%s FOR UPDATE",
                    (state.account_id,),
                )
                runtime.STORE.lock_character(
                    db, state.account_id, state.generation, current["id"], selected=True
                )
                actual = runtime.STORE.character(state.account_id, current["id"], db)
                if any(
                    actual[key] != current[key]
                    for key in ("map_id", "instance_id", "x", "y", "z")
                ):
                    raise ValueError("Intervention stele requester moved")
                packets, group = activate(db, runtime.STORE, actual, state.body)
        except ValueError as error:
            runtime.record(event="aguabrial_intervention_rejected", reason=str(error))
            runtime.send(state.connection, state.service, *information(str(error)))
            return True
        session.publish_settled_quest_packets(packets)
        if group is not None:
            location = actual["map_id"], actual["instance_id"]
            runtime.WORLD.emit_location(
                *location,
                *remove_message([actor["id"] for actor in group["members"][:-1]]),
            )
            runtime.WORLD.emit_location(
                *location,
                12608,
                runtime.owned_scene_spawn_group(
                    group["members"], group_id=group["group_id"]
                ),
            )
    return True
