"""Owner-only Spring side encounters within the installed Astrub temple route.

Installed scenario 1657 names the Master, its post-fight dialogue and the
Abomination's Eternal Firecracker action, but its server callback bodies are
absent. The local side encounter uses those original actions and stocks without
changing the temple's ordinary Grambo room, either monster's spells or combat
mechanics. The Firecracker is the reusable owned tool that opens the local fog
interaction before the normal fight.
"""

import secrets

from psycopg.types.json import Jsonb

from . import mission_progress, spring_missions, storage


MAP, ROUTE = 747, "quest-map-747-21367-1460"
ENTRY = (546, 21367, 1460)
MASTER, ABOMINATION = 2881, 2880
MASTER_ACTOR, ABOMINATION_ACTOR = -2251799893492881, -2251799893492880
START_MASTER, SPEAK_MASTER, USE_PETARD = 487, 496, 488
ABOMINATION_CRITERION = "IsAchievementRunning(1714) and GetItemQuantity(18022) > 0"
GROUP_PREFIX = "spring:temple:group:"
ACTION = {START_MASTER: (1712, 3246, MASTER), USE_PETARD: (1714, 3248, ABOMINATION)}
MASTER_ENTRY, MASTER_RETURN, ABOMINATION_SITE = (
    (-4, -1, 0),
    (-122, -9, 0),
    (-118, -9, 0),
)


def _row(actor, reference, action, instance, position):
    return dict(
        actor_id=actor,
        reference_id=reference,
        map_id=MAP,
        instance_id=instance,
        **dict(zip("xyz", position)),
        direction=3,
        dialogue_root=2527 if action == SPEAK_MASTER else None,
        action_ids=[action],
        interaction_range=2,
        enabled=True,
        provenance="local_spring_temple_side_encounter_1657",
    )


def qualified_placement(row):
    instance = row.get("instance_id", 0)
    if (
        type(instance) is not int
        or instance <= 0
        or row.get("native_capture_id") is not None
    ):
        return False
    placements = (
        _row(MASTER_ACTOR, MASTER, START_MASTER, instance, MASTER_ENTRY),
        _row(MASTER_ACTOR, MASTER, SPEAK_MASTER, instance, MASTER_RETURN),
        _row(ABOMINATION_ACTOR, ABOMINATION, USE_PETARD, instance, ABOMINATION_SITE),
    )
    return any(
        all(row.get(key) == value for key, value in exact.items())
        for exact in placements
    )


def _visit(db, character, generation=None, *, origin=None):
    if character.get("map_id") != MAP or character.get("instance_id", 0) <= 0:
        return None
    return db.execute(
        "SELECT i.instance_id,o.event_id,m.session_generation FROM dungeon_instances i "
        "JOIN dungeon_instance_members m USING(instance_id,party_id) "
        "JOIN dungeon_transition_outbox o USING(instance_id,party_id,character_id) "
        "WHERE i.instance_id=%s AND i.context_route_key=%s AND i.start_map_id=%s AND i.status='active' "
        "AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id)=(%s,%s,%s) "
        "AND m.character_id=%s AND m.status='active' "
        "AND (%s::text IS NULL OR m.session_generation=%s) "
        "AND NOT EXISTS (SELECT 1 FROM dungeon_instance_members other "
        "WHERE other.instance_id=i.instance_id AND other.character_id<>m.character_id) "
        "AND o.transition_kind='enter' AND o.source_map_id=i.entry_map_id AND o.source_instance_id=0 "
        "AND o.destination_map_id=i.start_map_id AND o.destination_instance_id=i.instance_id "
        "AND (%s::bigint IS NULL OR o.event_id=%s) "
        "ORDER BY o.event_id DESC LIMIT 1",
        (
            character["instance_id"],
            ROUTE,
            MAP,
            *ENTRY,
            character["id"],
            generation,
            generation,
            origin,
            origin,
        ),
    ).fetchone()


def _journal(db, character):
    row = db.execute(
        "SELECT state FROM character_achievement_progress WHERE character_id=%s",
        (character["id"],),
    ).fetchone()
    return {} if row is None else row["state"]


def _placement(character, journal):
    instance = character["instance_id"]
    running = journal.get("running", ())
    if 1712 in running:
        if 3246 in journal.get("objectives", ()):
            return _row(MASTER_ACTOR, MASTER, SPEAK_MASTER, instance, MASTER_RETURN)
        return _row(MASTER_ACTOR, MASTER, START_MASTER, instance, MASTER_ENTRY)
    if 1714 in running:
        return _row(
            ABOMINATION_ACTOR, ABOMINATION, USE_PETARD, instance, ABOMINATION_SITE
        )
    return None


def for_owner(db, store, character):
    if (
        store is None
        or character is None
        or not spring_missions.in_window(character, int(store.now().timestamp() * 1000))
        or _visit(db, character) is None
    ):
        return None
    return _placement(character, _journal(db, character))


def _advance(db, store, character, rows, quest, objective, now_ms, *, successor=None):
    before = storage.load_locked(db, character["id"])
    after, rewards, objectives, completed = mission_progress.advance_objective(
        before, rows[quest], objective, character=character, store=store, now_ms=now_ms
    )
    if not objectives:
        return []
    packets = spring_missions._persist(
        db,
        store,
        character,
        before,
        after,
        [(identity, "once", reward) for identity, reward in rewards],
        objectives,
        completed,
        now_ms,
    )
    if successor is not None and quest in completed:
        _, updates = spring_missions.start(
            db,
            character,
            storage.load_locked(db, character["id"]),
            rows[successor],
            now_ms,
            source=f"quest:{quest}",
        )
        packets.extend(updates)
    return packets


def admitted(db, store, session, resolved):
    """Credit the exact fresh or resumed observed temple entrance before bootstrap."""
    route = resolved["route"]
    if (
        (route.key, route.start_map_id) != (ROUTE, MAP)
        or (route.entry_map_id, route.entry_object_id, route.destination_id) != ENTRY
        or session.get("transition") is None
        or len(session["members"]) != 1
    ):
        return
    now_ms = int(store.now().timestamp() * 1000)
    (owner,) = session["members"]
    source = db.execute(
        "SELECT account_id FROM characters WHERE id=%s", (owner,)
    ).fetchone()
    character = store.character(source["account_id"], owner, db)
    if not spring_missions.in_window(character, now_ms):
        return
    before = storage.load_locked(db, owner)
    if 1711 not in before["running"] or 1710 not in before["completed"]:
        return
    visit = _visit(db, character)
    rows = spring_missions.definitions(db)
    if visit is None or rows is None:
        return
    packets = _advance(db, store, character, rows, 1711, 3244, now_ms, successor=1712)
    if packets:
        db.execute(
            "UPDATE dungeon_transition_outbox SET mission_packets=mission_packets || %s "
            "WHERE event_id=%s AND status='pending'",
            (
                Jsonb([[opcode, data.hex()] for opcode, data in packets]),
                visit["event_id"],
            ),
        )


def _retained(db, owner, instance, quest):
    return db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (owner, f"{GROUP_PREFIX}{instance}:{quest}"),
    ).fetchone()


def available_groups(db, store, instance):
    from wakfu_server import transport_criteria

    if not transport_criteria.evaluate(
        spring_missions.CALENDAR, {}, now_ms=int(store.now().timestamp() * 1000)
    ):
        return ()
    return db.execute(
        "SELECT g.* FROM combat_groups g JOIN dungeon_instances i USING(instance_id) "
        "JOIN dungeon_instance_members m USING(instance_id,party_id) "
        "JOIN character_achievement_events e ON e.character_id=m.character_id "
        "WHERE g.map_id=%s AND g.instance_id=%s AND g.status='available' "
        "AND i.status='active' AND m.status='active' AND i.context_route_key=%s "
        "AND starts_with(e.event_key,%s) AND e.payload->'owner'=to_jsonb(m.character_id) "
        "AND e.payload->'key'=jsonb_build_array(g.map_id,g.instance_id,g.group_id) "
        "AND e.payload->'members'=g.members ORDER BY g.group_id",
        (MAP, instance, ROUTE, GROUP_PREFIX),
    ).fetchall()


def _start(db, store, groups, character, visit, action, now_ms):
    from wakfu_server import monsters, quest_inventory
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns
    from wakfu_server.npc_actor_identity import allocate_block
    from .source_quest_encounters import ordinary_source_formation

    owner, instance = character["id"], visit["instance_id"]
    quest, _, breed = ACTION[action]
    if action == USE_PETARD and not quest_inventory.quantity(
        character, (spring_missions.FIRECRACKER,)
    ):
        raise ValueError("Bring the Eternal Firecracker from Donalangelo")
    old = _retained(db, owner, instance, quest)
    if old is not None:
        payload = old["payload"]
        group = db.execute(
            "SELECT status,members FROM combat_groups WHERE map_id=%s AND instance_id=%s AND group_id=%s",
            payload["key"],
        ).fetchone()
        if (
            group is None
            or group["status"] != "available"
            or group["members"] != payload["members"]
        ):
            raise ValueError("This owner encounter has already started")
        return payload
    pos = tuple(character[axis] for axis in "xyz")
    occupied = {
        tuple(monster[axis] for axis in "xyz")
        for group in groups.available(MAP, instance)
        for monster in group["members"]
    }
    occupied.add(MASTER_ENTRY if action == START_MASTER else ABOMINATION_SITE)
    (cell,) = ordinary_source_formation(
        published_geometry(MAP),
        pos,
        [breed],
        native_actor_catalog(),
        occupied,
        NativeSnColumns.from_published(MAP),
    )
    stock = monsters.reference(breed)
    monster = monsters.owned_instance(
        breed,
        stock["min_level"],
        -allocate_block(db, 1),
        map_id=MAP,
        instance_id=instance,
        x=cell[0],
        y=cell[1],
        z=cell[2],
    )
    key = (MAP, instance, secrets.randbits(51) + 1)
    payload = {
        "kind": "local_spring_temple_side_encounter",
        "owner": owner,
        "key": list(key),
        "members": [monster],
        "quest": quest,
        "action": action,
        "tool": spring_missions.FIRECRACKER if action == USE_PETARD else None,
        "origin_transition": visit["event_id"],
        "time_ms": now_ms,
    }
    if not storage.record_event(
        db, owner, f"{GROUP_PREFIX}{instance}:{quest}", payload
    ):
        raise ValueError("The temple encounter already has a retained group")
    groups.register_transaction(db, *key, [monster])
    return payload


def owner_group(db, store, character, generation, monsters, key):
    """Qualify just our durable original alongside Grambo's ordinary group."""
    if (
        key[0] != MAP
        or not key[1]
        or len(monsters) != 1
        or monsters[0]["ref"] not in (MASTER, ABOMINATION)
    ):
        return None
    quest = 1712 if monsters[0]["ref"] == MASTER else 1714
    saved = _retained(db, character["id"], key[1], quest)
    if saved is None:
        raise ValueError("The Spring temple encounter belongs to its original owner")
    payload = saved["payload"]
    if (
        payload["key"] != list(key)
        or payload["members"] != list(monsters)
        or payload["owner"] != character["id"]
        or _visit(db, character, generation, origin=payload["origin_transition"])
        is None
        or not spring_missions.in_window(character, int(store.now().timestamp() * 1000))
    ):
        raise ValueError(
            "The Spring encounter has no current owned temple authorization"
        )
    return payload


def bind_fight(db, store, character, generation, fight, monsters, key):
    payload = owner_group(db, store, character, generation, monsters, key)
    if payload is not None:
        storage.record_event(
            db,
            character["id"],
            f"spring:temple:fight:{fight}",
            dict(payload, fight_id=fight),
        )


def settle(db, store, character, event):
    from wakfu_server import npc_world
    from wakfu_server.combat_monster_world import remove_message

    if character.get("map_id") != MAP or event["original_breeds"] not in (
        [MASTER],
        [ABOMINATION],
    ):
        return []
    now_ms = int(store.now().timestamp() * 1000)
    if not spring_missions.in_window(character, now_ms):
        return []
    owner, fight = character["id"], event["fight_id"]
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (owner, f"spring:temple:fight:{fight}"),
    ).fetchone()
    if saved is None:
        return []
    payload = saved["payload"]
    quest, objective, breed = ACTION[payload["action"]]
    group = db.execute(
        "SELECT members,status FROM combat_groups WHERE (map_id,instance_id,group_id)=(%s,%s,%s)",
        payload["key"],
    ).fetchone()
    if (
        payload["key"][:2] != [MAP, character["instance_id"]]
        or payload["owner"] != owner
        or payload["fight_id"] != fight
        or event["original_monsters"] != [[payload["members"][0]["id"], breed]]
        or group is None
        or group["status"] != "defeated"
        or group["members"] != payload["members"]
        or _visit(db, character, origin=payload["origin_transition"]) is None
        or (quest == 1714 and payload["tool"] != spring_missions.FIRECRACKER)
    ):
        return []
    before = storage.load_locked(db, owner)
    rows = spring_missions.definitions(db)
    if (
        rows is None
        or quest not in before["running"]
        or objective in before["objectives"]
    ):
        return []
    packets = _advance(db, store, character, rows, quest, objective, now_ms)
    if not packets:
        return []
    actor = MASTER_ACTOR if quest == 1712 else ABOMINATION_ACTOR
    packets.append(remove_message((actor,)))
    row = _placement(character, storage.load_locked(db, owner))
    if row is not None:
        packets.append(npc_world.spawn(row))
    return packets


def handle(app):
    """Handle the original two Master actions and the original Firecracker action."""
    from contextlib import nullcontext

    from wakfu_server import npc_dialogue, npc_world
    from wakfu_server.application.source_quest_encounter_dispatch import _apply
    from wakfu_server.combat_monster_world import remove_message, spawn_group
    from wakfu_server.guild_haven_world import scene_context
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    previous = state.npc_dialogue_session
    context = getattr(previous, "spring_temple_offer", None)
    choosing = state.opcode == npc_dialogue.CHOICE_REQUEST and context is not None
    if choosing:
        actor, action = MASTER_ACTOR, SPEAK_MASTER
        request = npc_dialogue.decode_request(state.opcode, state.body)
    elif state.opcode == npc_world.INTERACTION_REQUEST and len(state.body) == 16:
        actor, action = npc_world.decode_interaction(state.body)
        if (actor, action) not in (
            (MASTER_ACTOR, START_MASTER),
            (MASTER_ACTOR, SPEAK_MASTER),
            (ABOMINATION_ACTOR, USE_PETARD),
        ):
            return False
        request = None
    elif state.opcode == npc_dialogue.OPEN_REQUEST and len(state.body) == 13:
        request = npc_dialogue.decode_request(state.opcode, state.body)
        if request != {
            "node_id": 2527,
            "speaker_id": MASTER_ACTOR,
            "speaker_type": npc_dialogue.NPC_SPEAKER,
        }:
            return False
        actor, action = MASTER_ACTOR, SPEAK_MASTER
    else:
        return False
    if (
        state.character is None
        or not state.loaded
        or state.fight is not None
        or state.spectator_session is not None
        or state.bag_session is not None
        or state.environment_ticket is not None
        or app.environment_blocked()
    ):
        raise ValueError(
            "Finish your current action before entering the temple encounter"
        )
    store, groups = runtime.STORE, runtime.COMBAT_GROUPS
    account, generation, owner = (
        state.account_id,
        state.generation,
        state.character["id"],
    )
    packets, payload, session = [], None, None
    prior_session = None
    with runtime.POSITIONS.account_barrier(account):
        runtime.flush_positions(
            account_id=account, generation=generation, character_id=owner
        )
        try:
            with groups.lock if action in ACTION else nullcontext(), store.connection() as db:
                _leased_owner(store, db, account, generation, state.character)
                now = store.now()
                _idle(db, owner, now)
                now_ms = int(now.timestamp() * 1000)
                character = store.character(account, owner, db)
                visit = _visit(db, character, generation)
                journal = storage.load_locked(db, owner)
                row = _placement(character, journal) if visit is not None else None
                rows = spring_missions.definitions(db) if row is not None else None
                if (
                    row is None
                    or rows is None
                    or character["hp"] <= 0
                    or not spring_missions.in_window(character, now_ms)
                    or (actor, [action]) != (row["actor_id"], row["action_ids"])
                    or not npc_world.nearby(character, row)
                ):
                    raise ValueError(
                        "This Spring action requires your own nearby temple encounter"
                    )
                if action in ACTION:
                    payload = _start(
                        db, store, groups, character, visit, action, now_ms
                    )
                elif choosing:
                    if context != (
                        account,
                        generation,
                        owner,
                        character["instance_id"],
                    ) or request != {"node_id": 2527, "choice_id": 6086}:
                        raise ValueError("Stale Master dialogue reply")
                    prior_session = (
                        previous.node_id,
                        previous.speaker_id,
                        previous.authorize_speaker,
                        previous.previous_choice_id,
                    )
                    packet = previous.choose(**request)
                    packets.extend(
                        _advance(
                            db,
                            store,
                            character,
                            rows,
                            1712,
                            3322,
                            now_ms,
                            successor=1713,
                        )
                    )
                    packets.extend((packet, remove_message((MASTER_ACTOR,))))
                else:
                    nodes = npc_dialogue.catalog()["node_index"]
                    if not any(
                        choice["id"] == 6086 for choice in nodes[2527]["choices"]
                    ):
                        raise ValueError("The installed Master acknowledgment changed")
                    session = npc_dialogue.DialogueSession(nodes, {(2527, 6086): 0})
                    session.spring_temple_offer = (
                        account,
                        generation,
                        owner,
                        character["instance_id"],
                    )
                    packets.append(
                        session.open(
                            2527,
                            MASTER_ACTOR,
                            lambda speaker, node: (speaker, node)
                            == (MASTER_ACTOR, 2527)
                            and state.character["id"] == owner
                            and npc_world.nearby(state.character, row),
                        )
                    )
        except BaseException:
            if prior_session is not None:
                (
                    previous.node_id,
                    previous.speaker_id,
                    previous.authorize_speaker,
                    previous.previous_choice_id,
                ) = prior_session
            raise
        if previous is not None:
            previous.close()
        state.npc_dialogue_session = session
        if payload is None:
            app.publish_settled_quest_packets(packets)
        else:
            if action == USE_PETARD:
                from wakfu_server.ecology_feedback import information

                packets.append(
                    information("The Eternal Firecracker clears the ritual fog.")
                )
            _apply(
                app,
                {
                    "character": character,
                    "target": payload["members"][0],
                    "packets": packets,
                    "scene_packet": (
                        12608,
                        spawn_group(
                            payload["members"],
                            group_id=payload["key"][2],
                            world_context=scene_context(store, *payload["key"][:2]),
                        ),
                    ),
                },
            )
    return True
