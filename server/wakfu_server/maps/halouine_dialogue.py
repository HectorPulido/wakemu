"""Authenticate the local seasonal Astrub NPCs and their native replies."""

import struct

from wakfu_server.achievements import (
    conversation,
    halouine_missions,
    lifecycle,
    storage,
)

from . import dungeon_entry_payment, npc_dialogue, npc_world, transport_criteria


MAP_ID = 527
VILLAGER = -2251799893492073
KATRINA = -2251799893492756
CAPTIVE = -2251799893494865


def _placement(actor, reference, action, root, position, direction, provenance):
    return {
        "actor_id": actor,
        "reference_id": reference,
        "map_id": MAP_ID,
        "instance_id": 0,
        **dict(zip("xyz", position)),
        "direction": direction,
        "dialogue_root": root,
        "action_ids": [action],
        "interaction_range": 3,
        "enabled": True,
        "provenance": provenance,
    }


PLACEMENTS = {
    VILLAGER: _placement(
        VILLAGER,
        2073,
        239,
        1930,
        (60, 64, 0),
        5,
        "local_halouine_villager_at_reviewed_cemetery_courtyard",
    ),
    KATRINA: _placement(
        KATRINA,
        2756,
        417,
        2284,
        (-86, -48, 0),
        3,
        "local_halouine_katrina_on_reachable_floor_near_native_8917_marker",
    ),
    CAPTIVE: _placement(
        CAPTIVE,
        4865,
        1045,
        4407,
        (-83, -49, 0),
        3,
        "local_halouine_captive_at_native_objective_8918_marker",
    ),
}

# The client contains the utterances and choices. These server edges connect
# the reviewed introductory offers to their matching material briefings.
CONVERSATION_PATHS = {
    (2285, 5499): ((2284, 5486, 2285),),
    (2286, 5500): ((2284, 5487, 2286),),
    (2287, 5501): ((2284, 5488, 2287),),
    (4406, 10797): ((2284, 10796, 4406),),
    (4405, 10795): ((2284, 10794, 4405),),
    (4409, 10803): ((4407, 10799, 4408), (4408, 10801, 4409)),
    (4411, 10805): ((4410, 10804, 4411),),
    (4413, 10807): ((2284, 10808, 4413),),
}
KATRINA_RETURN_CRITERION = (
    "IsAchievementRunning(4289) and IsAchievementObjectiveComplete(8918) "
    "and not IsAchievementObjectiveComplete(8919)"
)


def qualified_placement(row):
    known = PLACEMENTS.get(row.get("actor_id"))
    return (
        known is not None
        and row.get("native_capture_id") is None
        and all(row.get(key) == value for key, value in known.items())
    )


def _available(character, now_ms):
    return (
        character is not None
        and (character.get("map_id"), character.get("instance_id")) == (MAP_ID, 0)
        and transport_criteria.evaluate(
            halouine_missions.WINDOW, character, now_ms=now_ms
        )
    )


def _definitions(db):
    definitions = lifecycle._native(db, halouine_missions.DEFINITION_HASHES)
    if {
        quest: conversation._digest(definition)
        for quest, definition in definitions.items()
    } != halouine_missions.DEFINITION_HASHES:
        return None
    return definitions


def for_owner(db, store, character):
    if (
        store is None
        or not _available(character, int(store.now().timestamp() * 1000))
        or _definitions(db) is None
    ):
        return []
    return [
        dict(row, action_ids=list(row["action_ids"])) for row in PLACEMENTS.values()
    ]


def _begin(db, character, row, state, now_ms, generation, character_provider):
    native = npc_dialogue.catalog()
    nodes = native["node_index"]
    actor, reference = row["actor_id"], row["reference_id"]
    (action,) = row["action_ids"]
    quotes = {}
    for identity, edge in halouine_missions.EDGES.items():
        if identity[:2] != (reference, action):
            continue
        cycle = halouine_missions.offer_cycle(
            db, character, state, identity, now_ms=now_ms
        )
        if cycle is not None and all(
            dungeon_entry_payment.available(
                db, character["id"], item.reference, item.quantity
            )
            for item in edge.payment
        ):
            quotes[identity[2:]] = cycle

    root = 4410 if (4411, 10805) in quotes else row["dialogue_root"]
    graph = dict.fromkeys(quotes, 0)
    graph.update(
        ((node, choice), target)
        for terminal in quotes
        for (node, choice, target) in CONVERSATION_PATHS.get(terminal, ())
    )
    allowed = {root, *(node for node, _ in graph)}
    npc_dialogue.add_native_exits(graph, nodes, allowed)
    for node, choice in graph:
        if not any(item["id"] == choice for item in nodes[node]["choices"]):
            raise ValueError("The installed Al Howin dialogue changed")
    speaker = next(
        (item for item in native["speakers"] if item["ref"] == reference), None
    )
    expected_criterion = halouine_missions.CALENDAR if actor == KATRINA else ""
    if (
        speaker is None
        or {"id": action, "type": 4, "criteria": expected_criterion}
        not in speaker["actions"]
    ):
        raise ValueError("The installed Al Howin speaker action changed")

    owner = character["id"], character["account_id"], generation
    offered_choices = {choice for _, choice in graph}

    def authorize_node(node):
        return not node["criteria"] or (
            node["id"] == 4410
            and root == 4410
            and node["criteria"] == KATRINA_RETURN_CRITERION
        )

    session = npc_dialogue.DialogueSession(
        nodes,
        graph,
        authorize_node=authorize_node,
        authorize_choice=lambda item: item["id"] in offered_choices,
    )
    session.halouine_offer = (owner, actor, quotes)

    def authorize(speaker_id, node_id):
        current = character_provider()
        return (
            speaker_id == actor
            and node_id in allowed
            and (current["id"], current["account_id"]) == owner[:2]
            and npc_world.nearby(current, row)
        )

    return session, session.open(root, actor, authorize)


def _request(state):
    opcode, body = state.opcode, state.body
    session = state.npc_dialogue_session
    if opcode == npc_dialogue.CHOICE_REQUEST:
        offer = getattr(session, "halouine_offer", None)
        if offer is not None:
            return offer[1], npc_dialogue.decode_request(opcode, body), False
        return None
    if opcode == npc_world.INTERACTION_REQUEST and len(body) == 16:
        actor, action = npc_world.decode_interaction(body)
        if actor in PLACEMENTS:
            if action not in PLACEMENTS[actor]["action_ids"]:
                raise ValueError("That Al Howin action is unavailable")
            return actor, None, True
    if opcode == npc_dialogue.OPEN_REQUEST and len(body) == 13:
        request = npc_dialogue.decode_request(opcode, body)
        actor = request["speaker_id"]
        if actor in PLACEMENTS:
            allowed_roots = {PLACEMENTS[actor]["dialogue_root"]}
            if actor == KATRINA:
                allowed_roots.add(4410)
            if (
                request["speaker_type"] != npc_dialogue.NPC_SPEAKER
                or request["node_id"] not in allowed_roots
            ):
                raise ValueError("That Al Howin dialogue is unavailable")
            return actor, None, True
    return None


def handle(app):
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    incoming = _request(state)
    if incoming is None:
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
        raise ValueError("Finish your current action before talking about Al Howin")
    actor, request, opening = incoming
    row = PLACEMENTS[actor]
    account, generation, selected = (
        state.account_id,
        state.generation,
        state.character["id"],
    )
    store, prior = runtime.STORE, state.npc_dialogue_session
    session = prior
    previous = None
    committed = False
    try:
        with runtime.POSITIONS.account_barrier(account):
            runtime.flush_positions(account_id=account)
            with store.connection() as db:
                db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
                store.lock_character(db, account, generation, selected, selected=True)
                now = store.now()
                _idle(db, selected, now)
                character = store.character(account, selected, db)
                now_ms = int(now.timestamp() * 1000)
                if (
                    not _available(character, now_ms)
                    or character["hp"] <= 0
                    or not npc_world.nearby(character, row)
                ):
                    raise ValueError(
                        "Al Howin is unavailable or outside interaction range"
                    )
                definitions = _definitions(db)
                if definitions is None:
                    raise ValueError("The installed Al Howin quests are unavailable")
                if opening:
                    journal = storage.load_locked(db, selected)
                    packets = []
                    if actor == KATRINA:
                        journal, packets = halouine_missions.start_soul_story(
                            db, character, journal, definitions[4289], now_ms=now_ms
                        )
                    session, packet = _begin(
                        db,
                        character,
                        row,
                        journal,
                        now_ms,
                        generation,
                        lambda: state.character,
                    )
                    packets.append(packet)
                else:
                    owner, _, quotes = session.halouine_offer
                    if owner != (selected, account, generation):
                        raise ValueError("The Al Howin dialogue changed owner")
                    previous = (
                        session.node_id,
                        session.speaker_id,
                        session.authorize_speaker,
                        session.previous_choice_id,
                    )
                    terminal = request["node_id"], request["choice_id"]
                    packets = []
                    if terminal in quotes:
                        (action,) = row["action_ids"]
                        quest = halouine_missions.EDGES[
                            (row["reference_id"], action, *terminal)
                        ].quest
                        result = halouine_missions.settle(
                            db,
                            store,
                            character,
                            session,
                            definitions[quest],
                            row,
                            placement_sha256=conversation.placement_signature(row),
                            action_id=action,
                            offered_cycle=quotes[terminal],
                            **request,
                        )
                        packets.extend(result["packets"])
                    packet = session.choose(**request)
                    if packet is not None:
                        packets.append(packet)
            committed = True
            if opening and prior is not None:
                prior.close()
            state.npc_dialogue_session = (
                session if session.node_id is not None else None
            )
            app.publish_settled_quest_packets(packets)
    except BaseException:
        # Once published, the committed selection owns the terminal state.
        if previous is not None and not committed:
            (
                session.node_id,
                session.speaker_id,
                session.authorize_speaker,
                session.previous_choice_id,
            ) = previous
        raise
    return True
