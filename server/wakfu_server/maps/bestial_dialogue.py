"""Bestial reply adapters for installed actors and local meeting placements."""

from copy import copy

from wakfu_server import npc_dialogue, npc_protectors, npc_world
from wakfu_server.achievements import bestial_cuisine as cuisine
from wakfu_server.achievements import bestial_hunts, storage
from wakfu_server.achievements.recurring_turnin import _last

YEAST, GOULTARD = -2251799934992016, -1776810790485981
KARN, PASCAL = -2251799813691022, -2251799813691021
OPENINGS = {
    (YEAST, 429): (2775, 2297),
    (GOULTARD, 969): (4688, 4149),
    (KARN, 1392): (5774, 6873),
    (KARN, 1393): (5774, 6872),
    (PASCAL, 1391): (5773, 6874),
}
INTRO = {
    (2297, 14862): 11399,
    (4149, 14859): 11401,
    (6873, 14872): 11402,
    (6874, 14890): 11403,
}


def _local_placement(actor, reference, point, root, actions):
    return dict(
        actor_id=actor,
        reference_id=reference,
        map_id=527,
        instance_id=0,
        x=point[0],
        y=point[1],
        z=point[2],
        direction=3,
        interaction_range=2,
        dialogue_root=root,
        action_ids=actions,
        provenance="local_bestial_meeting_v1",
    )


LOCAL = {
    KARN: _local_placement(KARN, 5774, (-88, -41, 0), 6872, (1392, 1393)),
    PASCAL: _local_placement(PASCAL, 5773, (29, -37, 4), 6874, (1391,)),
}


def placement(row):
    return row == LOCAL.get(row["actor_id"])


def for_owner(db, store, character):
    if store is None or not cuisine.enabled(
        db, character, int(store.now().timestamp() * 1000)
    ):
        return ()
    return tuple(dict(row) for row in LOCAL.values())


def _actor(db, actor, reference, action):
    row = LOCAL.get(actor)
    if row is None:
        row = db.execute(
            "SELECT npc.*,row_to_json(capture) AS native_capture_contract, "
            "row_to_json(protector) AS native_protector_contract "
            "FROM world_dialogue_npcs npc LEFT JOIN native_captured_npc_contracts capture "
            "ON capture.actor_id=npc.native_capture_id "
            "LEFT JOIN native_captured_npc_protectors protector ON protector.actor_id=npc.native_capture_id "
            "WHERE npc.actor_id=%s AND npc.reference_id=%s AND npc.enabled FOR SHARE OF npc",
            (actor, reference),
        ).fetchone()
    if (
        row is None
        or (row["reference_id"], row["map_id"], row["instance_id"])
        != (
            reference,
            527,
            0,
        )
        or action not in row["action_ids"]
    ):
        raise ValueError("Bestial conversation source is unavailable")
    return row


def _edges(root, journal, period, cycle):
    objectives = set(journal["objectives"])
    daily = (
        period is not None
        and period["cycle_index"] == cycle
        and cuisine.DAILY in journal["running"]
        and period["completed_at_ms"] is None
    )
    edges = {}
    for (node, reply), objective in INTRO.items():
        if (
            node != root
            or objective in objectives
            or cuisine.INTRO in journal["completed"]
        ):
            continue
        index = cuisine.INTRO_STEPS.index(objective)
        if index == 0 or (
            cuisine.INTRO in journal["running"]
            and cuisine.INTRO_STEPS[index - 1] in objectives
        ):
            edges[(node, reply)] = None
    if root == 6874 and 11403 in objectives:
        if period is None or period["cycle_index"] < cycle:
            edges[(6874, 14898)] = None
        if daily and 11400 in objectives and 11412 not in objectives:
            edges[(6874, 14899)] = None
    if root == 6872 and daily and 11413 in objectives and 11407 not in objectives:
        edges.update({(6872, 14884): 6879, (6879, 14885): None})
    return edges


def _reply(db, store, character, session, requested, revision, cycle, now_ms):
    from wakfu_server.native_generic_rewards import _payment

    action = session.bestial_action_id
    edge = requested["node_id"], requested["choice_id"]
    if (
        edge[0] != session.node_id
        or edge not in session.graph
        or not session.authorize_speaker(session.speaker_id, requested["node_id"])
    ):
        raise ValueError("Pascal or Karn did not offer this Bestial reply")
    actor = session.bestial_actor
    source = dict(
        kind="bestial_installed_reply",
        actor_id=actor,
        source_reference=OPENINGS[actor, action][0],
        action_id=action,
        node_id=edge[0],
        choice_id=edge[1],
    )
    if edge in INTRO:
        return cuisine.advance(
            db,
            store,
            character,
            cuisine.definition(db, cuisine.INTRO, revision),
            INTRO[edge],
            now_ms,
            source=source,
        )
    if edge == (6874, 14898):
        packets = bestial_hunts.accept(
            db,
            store,
            character["account_id"],
            session.bestial_owner[2],
            character["id"],
            session,
            action_id=action,
            **requested,
        )
        return packets + cuisine.accepting_cuisine(
            db,
            store,
            character,
            cuisine.definition(db, cuisine.DAILY, revision),
            now_ms,
            cycle,
        )
    daily = cuisine.definition(db, cuisine.DAILY, revision)
    if edge == (6874, 14899):
        from wakfu_server.ecology_feedback import information

        packets = cuisine.advance(
            db, store, character, daily, 11412, now_ms, source=source, cycle=cycle
        )
        if packets:
            packets.append(
                information(
                    "At the Bestial workshop, use !bestial meatballs to prepare one "
                    "serving with 10 Savory Meat. Bring the serving to Karn."
                )
            )
        return packets
    if edge != (6879, 14885):
        return []
    updated, packets, payment = _payment(
        db,
        store,
        character,
        {"group_cod": cuisine.DISH, "group_coe": 1},
    )
    packets.extend(
        cuisine.advance(
            db,
            store,
            updated,
            daily,
            11407,
            now_ms,
            cycle=cycle,
            source=dict(source, payment=payment),
        )
    )
    journal = storage.load_locked(db, updated["id"])
    if 11407 not in journal["objectives"] or cuisine.DAILY not in journal["completed"]:
        raise ValueError("The offered Bestial dish is not ready for delivery")
    if cuisine.INTRO in journal["running"]:
        packets.extend(
            cuisine.advance(
                db,
                store,
                updated,
                cuisine.definition(db, cuisine.INTRO, revision),
                11404,
                now_ms,
                source=source,
            )
        )
    return packets


def _session(character_provider, row, actor, action, root, owner, edges):
    native = npc_dialogue.catalog()["node_index"]
    nodes = {
        key: dict(native[key]) for key in {root, *(v for v in edges.values() if v)}
    }
    # Preserve the installed close choice wherever it exists. No unreviewed
    # conditional reply can mutate Bestial progress.
    graph = dict(edges)
    for node, value in nodes.items():
        graph.update(
            {(node, x["id"]): None for x in value["choices"] if x["type"] == 10}
        )
    session = npc_dialogue.DialogueSession(
        nodes,
        graph,
        authorize_node=lambda n: True,
        authorize_choice=lambda choice: any(
            reply == choice["id"] for _, reply in graph
        ),
    )
    speaker_type, speaker = npc_protectors.speaker(row)

    def authorize(identity, node):
        now = character_provider()
        return (
            identity == speaker
            and node in nodes
            and (now["id"], now["account_id"]) == owner[:2]
            and npc_world.nearby(now, row)
        )

    session.bestial_owner, session.bestial_actor, session.bestial_action_id = (
        owner,
        actor,
        action,
    )
    return session, session.open(root, speaker, authorize, speaker_type=speaker_type)


def _owned_scene(app, db, *, required=True):
    state, store = app.state, app.runtime.STORE
    if (
        not state.loaded
        or state.fight is not None
        or state.spectator_session is not None
        or state.bag_session is not None
        or state.environment_ticket is not None
        or app.environment_blocked()
    ):
        raise ValueError("Finish your current action before using a Bestial activity")
    from wakfu_server.simple_item_actions import _idle

    owner = state.character["id"], state.account_id, state.generation
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (owner[1],))
    store.lock_character(db, owner[1], owner[2], owner[0], selected=True)
    now = store.now()
    now_ms = int(now.timestamp() * 1000)
    current = store.character(owner[1], owner[0], db)
    revision = cuisine.enabled(db, current, now_ms)
    if revision is None and not required:
        return owner, current, now_ms, None
    if revision is None or current["hp"] <= 0:
        raise ValueError("Bestial activities are closed outside their 2025 season")
    _idle(db, owner[0], now)
    return owner, current, now_ms, revision


def handle(app):
    state, runtime = app.state, app.runtime
    if state.character is None or (
        state.character["map_id"],
        state.character["instance_id"],
    ) != (527, 0):
        return False
    prior = state.npc_dialogue_session
    opening = None
    if state.opcode == npc_world.INTERACTION_REQUEST and len(state.body) == 16:
        opening = npc_world.decode_interaction(state.body)
        if opening not in OPENINGS:
            return False
    elif state.opcode == npc_dialogue.OPEN_REQUEST and len(state.body) == 13:
        request = npc_dialogue.decode_request(state.opcode, state.body)
        if request["speaker_type"] != npc_dialogue.NPC_SPEAKER:
            return False
        opening = next(
            (
                key
                for key, (_, root) in OPENINGS.items()
                if key[0] == request["speaker_id"] and root == request["node_id"]
            ),
            None,
        )
        if opening is None:
            return False
    elif state.opcode != npc_dialogue.CHOICE_REQUEST or not hasattr(
        prior, "bestial_owner"
    ):
        return False
    # No out-of-season request can shadow the ordinary Yeast or Goultard path.
    if (
        opening
        and bestial_hunts.selected(int(runtime.STORE.now().timestamp() * 1000)) is None
    ):
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(account_id=state.account_id)
        with runtime.STORE.connection() as db:
            owner, current, now_ms, revision = _owned_scene(
                app, db, required=not opening
            )
            if revision is None:
                return False
            _, cycle = bestial_hunts.selected(now_ms)
            journal = storage.load_locked(db, owner[0])
            period = _last(db, owner[0], cuisine.DAILY)
            if opening:
                actor, action = opening
                reference, root = OPENINGS[opening]
                edges = _edges(root, journal, period, cycle)
                if actor not in LOCAL and not edges:
                    return False
                row = _actor(db, actor, reference, action)
                if not npc_world.nearby(current, row):
                    raise ValueError("Approach the Bestial speaker first")
                packets = []
                if actor == YEAST:
                    packets.extend(
                        cuisine.introduce(
                            db,
                            runtime.STORE,
                            current,
                            cuisine.definition(db, cuisine.INTRO, revision),
                            now_ms,
                            source=dict(
                                kind="bestial_intro_dialogue",
                                actor_id=actor,
                                source_reference=reference,
                                action_id=action,
                                node_id=root,
                            ),
                        )
                    )
                session, packet = _session(
                    lambda: state.character,
                    row,
                    actor,
                    action,
                    root,
                    owner,
                    edges,
                )
                packets.append(packet)
            else:
                session = copy(prior)
                if session.bestial_owner != owner:
                    raise ValueError("The Bestial dialogue changed owner")
                actor, action = session.bestial_actor, session.bestial_action_id
                reference, root = OPENINGS[actor, action]
                if not npc_world.nearby(current, _actor(db, actor, reference, action)):
                    raise ValueError("Approach the Bestial speaker first")
                requested = npc_dialogue.decode_request(state.opcode, state.body)
                edge = requested["node_id"], requested["choice_id"]
                offered = _edges(root, journal, period, cycle)
                preview = copy(session)
                packet = preview.choose(**requested)
                packets = []
                if edge in offered:
                    packets.extend(
                        _reply(
                            db,
                            runtime.STORE,
                            current,
                            session,
                            requested,
                            revision,
                            cycle,
                            now_ms,
                        )
                    )
                elif edge[1] not in (-1, session.previous_choice_id) and edge[
                    1
                ] != next(
                    (
                        choice["id"]
                        for choice in session.nodes.get(edge[0], {}).get("choices", ())
                        if choice["type"] == 10
                    ),
                    None,
                ):
                    raise ValueError("That Bestial reply is no longer offered")
                session = preview
                if packet is not None:
                    packets.append(packet)
        if opening:
            if prior is not None:
                prior.close()
        state.npc_dialogue_session = session if session.node_id is not None else None
        app.publish_settled_quest_packets(packets)
    return True


def command(app, text):
    """Local player action for the absent native recipe at its actual table."""
    from wakfu_server.ecology_feedback import information
    from psycopg import Error as DatabaseError
    from psycopg_pool import PoolTimeout

    state, runtime = app.state, app.runtime
    try:
        if text.lower().split() != ["!bestial", "meatballs"]:
            raise ValueError("Usage: !bestial meatballs")
        if state.character is None:
            raise ValueError("Select a character to use the Bestial workshop")
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(account_id=state.account_id)
            with runtime.STORE.connection() as db:
                _, current, now_ms, _ = _owned_scene(app, db)
                packets = cuisine.make_meatballs(db, runtime.STORE, current, now_ms)
            app.publish_settled_quest_packets(packets)
    except (ValueError, DatabaseError, PoolTimeout) as error:
        runtime.send(state.connection, state.service, *information(str(error)))
