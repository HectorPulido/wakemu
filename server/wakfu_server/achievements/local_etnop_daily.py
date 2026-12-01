"""Native Etnop daily with a locally bound Astrub conversation and dungeon final."""

import logging
import struct

from wakfu_server import dungeon_criteria
from wakfu_server.dungeon_achievement_authority import queries_from_state

from . import lifecycle, recurring_missions, recurring_turnin, rewards, storage, wire
from .conversation import _digest


DAILY, OBJECTIVE = 2574, 5093
MILESTONE, MILESTONE_OBJECTIVE = 2607, 5170
COUNTER, THRESHOLD = "514", 3
REFERENCE, ACTION, ACTOR = 3606, 681, -2251799893493606
ROOT, BRIEFING, OFFER, ACCEPT, EXIT = 3165, 3166, 7867, 7868, 7854
REMINDER, UNAVAILABLE, REMINDER_EXIT = 4258, 10549, 10550
SETTING = "local_etnop_daily_v1"
POLICY = "wakemu.etnop-native-daily-v1"
CYCLE = {"cycle_policy": "fixed_native_anchor_v1"}
WINDOW = (
    "GetRealLevel() >= 10 and "
    "(IsAfter(03,04,2026,10,00,00) and IsBefore(17,04,2026,10,00,00))"
)
DEFINITION_HASHES = {
    DAILY: "926755f6e8cc9e68f42d17c9495af23868223d97efbbb5002c6e5a286f1e571b",
    MILESTONE: "9323799634513bc321b5f522025f889cf2239c8edc98d6e81552785ff655ff4c",
}
PLACEMENT = dict(
    actor_id=ACTOR,
    reference_id=REFERENCE,
    map_id=527,
    instance_id=0,
    # The marker's own column is disconnected from the public walking floor.
    x=6,
    y=-12,
    z=0,
    direction=1,
    dialogue_root=ROOT,
    action_ids=[ACTION],
    interaction_range=2,
    enabled=True,
    provenance="local_etnop_at_native_objective_5172_floor",
)


def _eligible(db, store, character, now_ms):
    level = character.get("level")
    if type(level) is not int or level < 10:
        return False
    if not dungeon_criteria.evaluate(store, WINDOW, character=character, now_ms=now_ms):
        return False
    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    return row is not None and row["value"] == {"enabled": True, "policy": POLICY}


def _definitions(db):
    definitions = lifecycle._native(db, DEFINITION_HASHES)
    if {
        identity: _digest(row) for identity, row in definitions.items()
    } != DEFINITION_HASHES:
        raise ValueError("The installed Etnop definitions changed")
    if definitions[DAILY]["cjI"] != WINDOW:
        raise ValueError("The native Etnop window changed")
    return definitions


def qualified_placement(row):
    return row.get("native_capture_id") is None and all(
        row.get(field) == value for field, value in PLACEMENT.items()
    )


def for_owner(db, store, character):
    if (
        store is not None
        and character is not None
        and (character["map_id"], character.get("instance_id", 0)) == (527, 0)
        and _eligible(db, store, character, int(store.now().timestamp() * 1000))
    ):
        return dict(PLACEMENT, action_ids=[ACTION])
    return None


def dialogue(character_provider, owner, can_offer):
    from wakfu_server import npc_dialogue, npc_world

    native = npc_dialogue.catalog()
    nodes = native["node_index"]
    speaker = next(row for row in native["speakers"] if row["ref"] == REFERENCE)
    installed = {
        (node_id, choice["id"]): (choice["type"], choice["criteria"])
        for node_id in (ROOT, BRIEFING, REMINDER)
        for choice in nodes[node_id]["choices"]
    }
    required = {
        (ROOT, OFFER): (5, "GetRealLevel() >= 10 and CanResetAchievement(2574)"),
        (ROOT, UNAVAILABLE): (
            5,
            "GetRealLevel() >= 10 and not CanResetAchievement(2574)",
        ),
        (BRIEFING, ACCEPT): (5, ""),
        (ROOT, EXIT): (10, ""),
        (BRIEFING, 7916): (10, ""),
        (REMINDER, REMINDER_EXIT): (10, ""),
    }
    if speaker["actions"] != [{"id": ACTION, "type": 4, "criteria": ""}] or any(
        installed.get(edge) != choice for edge, choice in required.items()
    ):
        raise ValueError("The installed Etnop conversation changed")
    graph = {(ROOT, EXIT): 0}
    if can_offer:
        graph.update(
            {(ROOT, OFFER): BRIEFING, (BRIEFING, ACCEPT): 0, (BRIEFING, 7916): 0}
        )
    else:
        graph.update({(ROOT, UNAVAILABLE): REMINDER, (REMINDER, REMINDER_EXIT): 0})
    action_ids = {choice_id for _, choice_id in graph}
    session = npc_dialogue.DialogueSession(
        nodes, graph, authorize_choice=lambda choice: choice["id"] in action_ids
    )
    session.etnop_daily = True

    def authorize(actor_id, node_id):
        character = character_provider()
        return (
            actor_id == ACTOR
            and node_id in (ROOT, BRIEFING, REMINDER)
            and (character["id"], character["account_id"]) == owner
            and npc_world.nearby(character, PLACEMENT)
        )

    return session, session.open(ROOT, ACTOR, authorize)


def handle(app):
    from wakfu_server import npc_dialogue, npc_world
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    session = state.npc_dialogue_session
    opening = (
        state.opcode == npc_world.INTERACTION_REQUEST
        and state.body == struct.pack(">qq", ACTOR, ACTION)
    )
    choosing = state.opcode == npc_dialogue.CHOICE_REQUEST and getattr(
        session, "etnop_daily", False
    )
    if not opening and not choosing:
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
        raise ValueError("Finish your current action before talking to Etnop")
    store, owner = runtime.STORE, state.character["id"]
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(account_id=state.account_id)
        with store.connection() as db:
            db.execute(
                "SELECT id FROM accounts WHERE id=%s FOR UPDATE", (state.account_id,)
            )
            store.lock_character(
                db, state.account_id, state.generation, owner, selected=True
            )
            _idle(db, owner, store.now())
            character = store.character(state.account_id, owner, db)
            now_ms = int(store.now().timestamp() * 1000)
            placement = for_owner(db, store, character)
            if (
                placement is None
                or character["hp"] <= 0
                or not npc_world.nearby(character, placement)
            ):
                raise ValueError("Etnop is unavailable or outside interaction range")
            definition = _definitions(db)[DAILY]
            if opening:
                session, packet = dialogue(
                    lambda: state.character,
                    (owner, state.account_id),
                    recurring_turnin.can_offer(
                        db, character, definition, CYCLE, now_ms=now_ms
                    ),
                )
                packets = [packet]
            else:
                request = npc_dialogue.decode_request(state.opcode, state.body)
                accepting = (request["node_id"], request["choice_id"]) == (
                    BRIEFING,
                    ACCEPT,
                )
                if accepting:
                    if (
                        session.node_id != BRIEFING
                        or session.speaker_id != ACTOR
                        or session.previous_choice_id != OFFER
                        or not session.authorize_speaker(ACTOR, BRIEFING)
                        or session.graph.get((BRIEFING, ACCEPT)) != 0
                    ):
                        raise ValueError("Etnop requires his offered daily briefing")
                    packets = recurring_turnin.accept(
                        db, store, character, definition, CYCLE
                    )
                    cycle = recurring_missions.cycle_index(
                        definition, now_ms, policy=CYCLE["cycle_policy"]
                    )
                    if not storage.record_event(
                        db,
                        owner,
                        f"etnop-daily:{cycle}:accept",
                        _acceptance_fact(owner),
                    ):
                        raise ValueError("Etnop acceptance receipt already exists")
                else:
                    packets = []
                packet = session.choose(**request)
                if packet is not None:
                    packets.append(packet)
        if opening and state.npc_dialogue_session is not None:
            state.npc_dialogue_session.close()
        state.npc_dialogue_session = session if session.node_id is not None else None
        app.publish_settled_quest_packets(packets)
    return True


def _acceptance_fact(owner):
    return dict(
        kind=POLICY,
        owner=owner,
        actor_id=ACTOR,
        reference_id=REFERENCE,
        action_id=ACTION,
        node_id=BRIEFING,
        choice_id=ACCEPT,
    )


def _qualified_final(db, character, fight, event, accepted_at_ms):
    from wakfu_server import dungeon_difficulty

    from .ogrest_wrath_dungeons import _final

    dungeon = event["completed_dungeon_id"]
    actor = fight.actors.get(character["id"])
    if (
        actor is None
        or actor.controlled is not True
        or actor.owner_id != character["account_id"]
        or actor.team != fight.winner
        or getattr(actor, "pve_withdrawn", False)
        or fight.id != event["fight_id"]
    ):
        return None
    final = _final(db, character, fight.id, dungeon)
    if final is None:
        return None
    try:
        native = dungeon_difficulty.definition(db, dungeon)
    except ValueError:
        return None
    snapshot = final["snapshot"]
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("schema_version") != 1
        or snapshot.get("instance_id") != final["instance_id"]
        or snapshot.get("selection_revision") != final["selection_revision"]
        or snapshot.get("profile_key") != native["profile_key"]
    ):
        return None
    cap = dungeon_difficulty.ceiling_band(native["native_level"])
    level = actor.effective_level
    if type(level) is not int or not 0 < level <= cap:
        return None
    row = db.execute(
        "SELECT r.rooms->-1 AS final, f.created_at FROM dungeon_room_runs r "
        "JOIN combat_fights f ON f.id=%s WHERE r.instance_id=%s",
        (fight.id, final["instance_id"]),
    ).fetchone()
    if row is None or int(row["created_at"].timestamp() * 1000) < accepted_at_ms:
        return None
    if not any(
        monster["role"] == "boss" and monster["ref_id"] in event["original_breeds"]
        for monster in row["final"]["monsters"]
    ):
        return None
    return level, cap


def _milestone(after, now_ms):
    count = after["variables"].get(COUNTER, 0) + 1
    if count >= 2**63:
        raise ValueError("Etnop daily counter overflow")
    after["variables"][COUNTER] = count
    if MILESTONE in after["completed"]:
        return False
    if MILESTONE not in after["running"]:
        after["running"] = sorted((*after["running"], MILESTONE))
        lifecycle.retain_activation(after)
    if count < THRESHOLD:
        return False
    after["objectives"] = sorted(set(after["objectives"]) | {MILESTONE_OBJECTIVE})
    after["completed"] = sorted(set(after["completed"]) | {MILESTONE})
    after["running"].remove(MILESTONE)
    after["tracking"] = [value for value in after["tracking"] if value != MILESTONE]
    after["completion_dates"][str(MILESTONE)] = now_ms
    after["recent"] = (after["recent"] + [dict(id=MILESTONE, date_ms=now_ms)])[-255:]
    return True


def settle(db, store, character, fight, event):
    """Consume only this cycle's accepted, genuine at-level dungeon victory."""
    now_ms = int(store.now().timestamp() * 1000)
    if not _eligible(db, store, character, now_ms):
        return []
    owner = character["id"]
    cycle_row = db.execute(
        "SELECT r.cycle_index,r.accepted_at_ms,r.completed_at_ms,e.payload "
        "FROM character_recurring_mission_cycles r "
        "JOIN character_achievement_events e ON e.character_id=r.character_id "
        "AND e.event_key='etnop-daily:'||r.cycle_index||':accept' "
        "WHERE r.character_id=%s AND r.definition_id=%s ORDER BY r.cycle_index DESC LIMIT 1",
        (owner, DAILY),
    ).fetchone()
    if cycle_row is None or cycle_row["completed_at_ms"] is not None:
        return []
    if cycle_row["payload"] != _acceptance_fact(owner):
        raise ValueError("Invalid owned Etnop daily acceptance")
    definitions = _definitions(db)
    daily = definitions[DAILY]
    cycle = recurring_missions.cycle_index(daily, now_ms, policy=CYCLE["cycle_policy"])
    if cycle != cycle_row["cycle_index"]:
        return []
    before = storage.load_locked(db, owner)
    if not dungeon_criteria.evaluate(
        store,
        daily["aHe"],
        character=character,
        now_ms=now_ms,
        queries=queries_from_state(before, now_ms=now_ms),
    ):
        return []
    qualified = _qualified_final(
        db, character, fight, event, cycle_row["accepted_at_ms"]
    )
    if qualified is None:
        return []
    level, cap = qualified
    after, granted, changed = recurring_missions.finish(
        before,
        daily,
        OBJECTIVE,
        now_ms=now_ms,
        accepted_cycle=cycle,
        policy=CYCLE["cycle_policy"],
    )
    if not changed:
        raise ValueError("Etnop completion has no matching active daily")
    if not storage.record_event(
        db,
        owner,
        f"etnop-daily:{cycle}:final",
        dict(
            kind=POLICY,
            fight_id=fight.id,
            dungeon=event["completed_dungeon_id"],
            effective_level=level,
            dungeon_cap=cap,
        ),
    ):
        raise ValueError("Etnop final receipt already exists")
    objectives, completed = [OBJECTIVE], [DAILY]
    claims = [(DAILY, f"cycle:{cycle}", reward) for reward in granted]
    if _milestone(after, now_ms):
        objectives.append(MILESTONE_OBJECTIVE)
        completed.append(MILESTONE)
        claims.extend(
            (MILESTONE, "once", reward) for reward in definitions[MILESTONE]["cjK"]
        )
    for identity, reward_cycle, reward in claims:
        rewards.validate(reward)
        if not storage.claim_reward(
            db, owner, identity, reward_cycle, reward["d"], reward
        ):
            raise ValueError("Etnop reward already exists before its final")
    updated = db.execute(
        "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
        "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s AND completed_at_ms IS NULL",
        (now_ms, owner, DAILY, cycle),
    )
    if updated.rowcount != 1:
        raise ValueError("Etnop completion lost its accepted cycle")
    storage.store(db, owner, after)
    packets = wire.changes(
        owner, before, after, objectives, completed, now_ms, definitions=definitions
    )
    from . import local_fleaster_chocolate

    try:
        with db.transaction():
            chocolate_packets = local_fleaster_chocolate.after_daily(
                db, character, now_ms=now_ms
            )
    except Exception:
        logging.getLogger(__name__).exception(
            "Etnop local fair prize settlement failed for character %s", owner
        )
    else:
        packets.extend(chocolate_packets)
    return packets
