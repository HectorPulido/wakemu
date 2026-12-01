"""Original Trool Fair tree and attraction, with authored quest settlement."""

from hashlib import sha256
import struct

from wakfu_server.achievements import lifecycle, recurring_missions, storage, wire
from wakfu_server.achievements.recurring_turnin import _last


FAIR = 337
TREE = 21532
ATTRACTION = 17399
WINDOW = "IsAfter(01,12,2026,10,00,00) and IsBefore(02,01,2027,23,59,59)"
TREE_CRITERION = f"GetRealLevel() >= 25 and ({WINDOW})"
ENTRY_CRITERION = f"({WINDOW}) and IsAchievementComplete(834)"
POLICY = "fixed_native_anchor_v1"
ANCHOR = 1796119200000
CLOSE_MS = 1798934399000
PERIOD = 2764800
DESTINATION = dict(map_id=472, instance_id=0, x=4, y=-3, z=-80, direction=7)
FATHER_ACTOR = -2251799893472835
FATHER_ACTION = 1065
# Local meeting placement. The installed scenario names Father but does not
# retain the NPC placement or the executed objective callback.
_FATHER = dict(
    actor_id=FATHER_ACTOR,
    reference_id=4885,
    map_id=472,
    instance_id=0,
    x=7,
    y=-5,
    z=-80,
    direction=3,
    interaction_range=2,
    dialogue_root=None,
    action_ids=(FATHER_ACTION,),
    provenance="local_kwismas_father_meeting",
)
_SOURCES = {
    TREE: (
        ((51, -118, 0), (52, -119, 0)),
        "64580764c72d8e02aed2e171dba764fc556ead28470453d2fbf39c0b526b485d",
    ),
    ATTRACTION: (
        ((46, -121, 0),),
        "0be4438e292a3ceb3c33e2ed659fec052e05b6f7389ddb520b9d1fed61a3fbe5",
    ),
}


def request(character, body):
    if (character["map_id"], character.get("instance_id", 0)) != (FAIR, 0):
        return None
    if len(body) != 12:
        return None
    object_id, action, parameter = struct.unpack(">qHH", body)
    return (
        object_id if object_id in _SOURCES and (action, parameter) == (0, 0) else None
    )


def _verify_source(character, object_id):
    from wakfu_server import world_static

    approaches, digest = _SOURCES[object_id]
    if tuple(character[key] for key in "xyz") not in approaches:
        raise ValueError("Approach the Kwismas object before using it")
    source = next(
        (row for row in world_static.objects(FAIR) if row["id"] == object_id), None
    )
    if (
        source is None
        or source["type"] != "GenericActivableInteractiveElement"
        or sha256(bytes.fromhex(source["payload_hex"])).hexdigest() != digest
    ):
        raise ValueError("Kwismas source differs from its installed object")


def _definitions(db, *identities):
    expected = {
        834: ((1675,), TREE_CRITERION),
        835: ((1676, 1677), "IsAchievementComplete(834)"),
        836: ((1678, 1679, 1680, 1710), ""),
        837: ((1681,), "IsAchievementComplete(836)"),
        1691: ((3183,), "GetRealLevel() >= 25 and IsAchievementComplete(837)"),
    }
    identities = identities or (834, 835)
    rows = lifecycle._native(db, identities)
    for identity in identities:
        objectives, criterion = expected[identity]
        row = rows.get(identity, {})
        if tuple(obj["d"] for obj in row.get("cjJ", ())) != objectives or (
            row.get("cjT"),
            row.get("cjU"),
            row.get("cjP"),
            row.get("cjI"),
        ) != (ANCHOR, PERIOD, 25, criterion):
            raise ValueError("Kwismas quest definition changed")
    return rows


def _advance(db, store, character, definition, now_ms, *, source, objective=None):
    from wakfu_server.achievements.service import drain_rewards

    owner, identity = character["id"], definition["d"]
    before = storage.load_locked(db, owner)
    current = recurring_missions.cycle_index(definition, now_ms, policy=POLICY)
    previous = _last(db, owner, identity)
    fact = dict(
        quest_id=identity,
        cycle=current,
        **source,
    )
    key = f"kwismas:{identity}:{current}"
    packets = []
    if previous is None or previous["cycle_index"] != current:
        if previous is None and identity in (*before["running"], *before["completed"]):
            return []  # Preserve an existing save without an owned cycle receipt.
        after, _, _ = recurring_missions.begin(
            before,
            definition,
            now_ms=now_ms,
            previous_cycle=None if previous is None else previous["cycle_index"],
            policy=POLICY,
        )
        if not storage.record_event(
            db,
            owner,
            key + ":accept",
            fact | {"kind": "kwismas_native_source_acceptance"},
        ):
            raise ValueError("Kwismas acceptance receipt lacks progress")
        db.execute(
            "INSERT INTO character_recurring_mission_cycles "
            "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES (%s,%s,%s,%s)",
            (owner, identity, current, now_ms),
        )
        storage.store(db, owner, after)
        if previous is not None:
            packets.append((13205, struct.pack(">qi", owner, identity)))
            before = recurring_missions.reset(before, definition)
        packets.extend(
            wire.changes(
                owner,
                before,
                after,
                [],
                [],
                now_ms,
                definitions={identity: definition},
                already_reset=(identity,) if previous is not None else (),
            )
        )
        before = after
    elif previous["completed_at_ms"] is not None:
        return []
    if objective is None or objective in before["objectives"]:
        return packets
    after, rewards, changed = recurring_missions.finish(
        before,
        definition,
        objective,
        now_ms=now_ms,
        accepted_cycle=current,
        policy=POLICY,
    )
    kind = (
        "kwismas_local_conversation_objective"
        if source.get("source_kind") == "local_npc_conversation"
        else "kwismas_native_source_objective"
    )
    if not changed or not storage.record_event(
        db,
        owner,
        f"{key}:{objective}",
        fact | {"kind": kind, "objective_id": objective},
    ):
        raise ValueError("Kwismas objective receipt lacks progress")
    completed = [identity] if identity in after["completed"] else []
    for reward in rewards:
        storage.claim_reward(
            db, owner, identity, f"cycle:{current}", reward["d"], reward
        )
    if completed:
        db.execute(
            "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
            "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s AND completed_at_ms IS NULL",
            (now_ms, owner, identity, current),
        )
    storage.store(db, owner, after)
    packets.extend(
        wire.changes(
            owner,
            before,
            after,
            [objective],
            completed,
            now_ms,
            definitions={identity: definition},
        )
    )
    packets.extend(drain_rewards(db, store, character))
    return packets


def father_placement(row):
    """Qualify only the exact, locally staged noncombat actor."""
    return row == _FATHER


def current_cycle_quest(
    db, store, character, state, now_ms, identity, *, completed=False
):
    """Qualify an actual retained acceptance or completion in this season."""
    from wakfu_server import dungeon_criteria

    if identity not in state["completed" if completed else "running"] or not (
        dungeon_criteria.evaluate(
            store, TREE_CRITERION, character=character, now_ms=now_ms
        )
    ):
        return None
    previous = _last(db, character["id"], identity)
    if previous is None or (previous["completed_at_ms"] is not None) != completed:
        return None
    definition = _definitions(db, identity)[identity]
    if previous["cycle_index"] == recurring_missions.cycle_index(
        definition, now_ms, policy=POLICY
    ):
        return definition
    return None


def _meeting_definition(db, store, character, state, now_ms):
    if 1676 not in state["objectives"] or 1677 in state["objectives"]:
        return None
    return current_cycle_quest(db, store, character, state, now_ms, 835)


def _clothing_offer(db, store, character, state, now_ms):
    meeting = current_cycle_quest(
        db, store, character, state, now_ms, 835, completed=True
    )
    if meeting is None:
        return None
    cycle = recurring_missions.cycle_index(meeting, now_ms, policy=POLICY)
    previous = _last(db, character["id"], 836)
    if (
        previous is not None
        and previous["cycle_index"] == cycle
        or (previous is None and 836 in (*state["running"], *state["completed"]))
    ):
        return None
    return _definitions(db, 836)[836]


def father_for_owner(db, store, character):
    if (
        character is None
        or store is None
        or (character["map_id"], character.get("instance_id", 0))
        != (DESTINATION["map_id"], 0)
    ):
        return None
    authority = db.execute(
        "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
        (character["id"],),
    ).fetchone()
    if authority is None:
        return None
    state = authority["snapshot"]
    now_ms = int(store.now().timestamp() * 1000)
    if (
        _meeting_definition(db, store, character, state, now_ms)
        or current_cycle_quest(db, store, character, state, now_ms, 836)
        or _clothing_offer(db, store, character, state, now_ms)
    ):
        return dict(_FATHER)
    return None


def father_request(opcode, body):
    return opcode == 13222 and body == struct.pack(">qq", FATHER_ACTOR, FATHER_ACTION)


def talk_to_father(
    store, account_id, generation, snapshot, *, loaded, blocked, character_provider
):
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.ecology_feedback import information
    from wakfu_server.npc_approach_target import approach_cells
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    if not loaded or blocked:
        raise ValueError("Speak to Father Kwismas outside combat or occupations.")
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, snapshot)
        character = store.character(account_id, snapshot["id"], db)
        if (character["map_id"], character["instance_id"]) != (
            DESTINATION["map_id"],
            0,
        ):
            raise ValueError("Father Kwismas is inside the attraction.")
        geometry = published_geometry(character["map_id"])
        if tuple(character[axis] for axis in "xyz") not in approach_cells(
            geometry, _FATHER
        ):
            raise ValueError("Walk up to Father Kwismas to speak with him.")
        now = store.now()
        _idle(db, character["id"], now)
        now_ms = int(now.timestamp() * 1000)
        state = storage.load_locked(db, character["id"])
        definition = _meeting_definition(db, store, character, state, now_ms)
        offer = (
            None
            if definition is not None
            else _clothing_offer(db, store, character, state, now_ms)
        )
        if definition is None and offer is None:
            from wakfu_server import kwismas_clothing

            return kwismas_clothing.open_dialogue(
                db,
                store,
                character,
                state,
                now_ms,
                account_id,
                generation,
                character_provider=character_provider,
            )
        source = dict(
            map_id=character["map_id"],
            source_kind="local_npc_conversation",
            actor_id=FATHER_ACTOR,
            npc_reference=_FATHER["reference_id"],
            action_id=FATHER_ACTION,
        )
        packets = []
        if definition is not None:
            packets.extend(
                _advance(
                    db,
                    store,
                    character,
                    definition,
                    now_ms,
                    source=source,
                    objective=1677,
                )
            )
        packets.extend(
            _advance(
                db,
                store,
                character,
                offer or _definitions(db, 836)[836],
                now_ms,
                source=source,
            )
        )
        return None, [
            information(
                "Father Kwismas says: The gifts and deer made off with my outfit. "
                "Please bring the pieces back to me."
            ),
            *packets,
        ]


def interact(store, account_id, generation, snapshot, body, *, loaded, blocked):
    from wakfu_server import dungeon_criteria, mission_transport
    from wakfu_server.dungeon_achievement_authority import queries_from_state
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    object_id = request(snapshot, body)
    if not loaded or blocked or object_id is None:
        raise ValueError("Kwismas requires a loaded idle owner")
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, snapshot)
        character = store.character(account_id, snapshot["id"], db)
        if request(character, body) != object_id:
            raise ValueError("Kwismas object is outside the current scene")
        _verify_source(character, object_id)
        now = store.now()
        _idle(db, character["id"], now)
        now_ms = int(now.timestamp() * 1000)
        state = storage.load_locked(db, character["id"])
        if not dungeon_criteria.evaluate(
            store,
            TREE_CRITERION if object_id == TREE else ENTRY_CRITERION,
            character=character,
            now_ms=now_ms,
            queries=queries_from_state(state, now_ms=now_ms),
        ):
            raise ValueError("Kwismas source is not available for this owner")
        definitions = _definitions(db)
        if object_id == TREE:
            packets = _advance(
                db,
                store,
                character,
                definitions[834],
                now_ms,
                source=dict(map_id=FAIR, object_id=TREE, effect_reference=105),
                objective=1675,
            )
            if 834 in storage.load_locked(db, character["id"])["completed"]:
                packets.extend(
                    _advance(
                        db,
                        store,
                        character,
                        definitions[835],
                        now_ms,
                        source=dict(map_id=FAIR, object_id=TREE, effect_reference=105),
                    )
                )
            return None, packets
        saved, packets = mission_transport.public_transition_locked(
            db, store, account_id, generation, character, DESTINATION
        )
        packets.extend(
            _advance(
                db,
                store,
                saved,
                definitions[835],
                now_ms,
                source=dict(map_id=FAIR, object_id=ATTRACTION, effect_reference=101),
                objective=1676,
            )
        )
        return store.character(account_id, saved["id"], db), packets


def handle(app):
    from wakfu_server.ecology_feedback import information

    state, runtime = app.state, app.runtime
    identity = request(state.character, state.body)
    if identity is None:
        return False
    try:
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            saved, packets = interact(
                runtime.STORE,
                state.account_id,
                state.generation,
                state.character,
                state.body,
                loaded=state.loaded,
                blocked=app.environment_blocked()
                or state.environment_ticket is not None,
            )
    except ValueError as error:
        runtime.record(
            event="kwismas_interaction_rejected",
            actor_id=state.character["id"],
            object_id=identity,
            reason=str(error),
        )
        runtime.send(state.connection, state.service, *information(str(error)))
        return True
    if saved is not None:
        app.publish_public_transport(DESTINATION, saved, generic_route=True)
    app.publish_settled_quest_packets(packets)
    return True
