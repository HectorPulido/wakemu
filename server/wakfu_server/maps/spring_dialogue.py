"""Existing Astrub actors and native replies for the Spring event."""

import struct

from wakfu_server.achievements import spring_missions, storage

from . import halouine_dialogue, npc_dialogue, npc_world


KATRINA = halouine_dialogue.KATRINA
DONALANGELO = -2251799934992162
PLACEMENT = dict(
    halouine_dialogue.PLACEMENTS[KATRINA],
    dialogue_root=3786,
    action_ids=[821],
    provenance="local_spring_katrina_on_reviewed_astrub_floor",
)
DAILY_REPLIES = {9462: 3101, 9467: 3102}
DONALANGELO_REPLIES = {
    1713: ((2136, 6011), (2525, 6084)),
    1728: ((2136, 6013), (2526, 6085)),
}


def qualified_placement(row):
    return row.get("native_capture_id") is None and all(
        row.get(key) == value for key, value in PLACEMENT.items()
    )


def for_owner(db, store, character):
    if (
        store is None
        or character is None
        or character.get("map_id") != 527
        or not spring_missions.available(character, int(store.now().timestamp() * 1000))
        or spring_missions.definitions(db) is None
    ):
        return None
    return dict(PLACEMENT, action_ids=[821])


def _source(db, actor):
    if actor == KATRINA:
        return PLACEMENT, 821
    row = db.execute(
        "SELECT * FROM world_dialogue_npcs WHERE actor_id=%s AND enabled FOR SHARE",
        (DONALANGELO,),
    ).fetchone()
    if row is None or (
        row["reference_id"],
        row["map_id"],
        row["instance_id"],
        row["x"],
        row["y"],
        row["z"],
        row["dialogue_root"],
        row["action_ids"],
    ) != (2542, 546, 0, -9, -6, 3, 2136, [346]):
        raise ValueError("Donalangelo's native seasonal speaker changed")
    return row, 346


def _begin(db, character, journal, rows, row, action, now_ms, generation, provider):
    actor, root = row["actor_id"], row["dialogue_root"]
    today = {}
    if actor == KATRINA:
        native = npc_dialogue.catalog()
        nodes = native["node_index"]
        speaker = next(item for item in native["speakers"] if item["ref"] == 2756)
        if {"id": 821, "type": 4, "criteria": spring_missions.CALENDAR} not in speaker[
            "actions"
        ]:
            raise ValueError("Katrina's seasonal action changed")
        for choice, quest in DAILY_REPLIES.items():
            cycle = spring_missions.daily_offer(
                db, character, journal, rows[quest], now_ms
            )
            if cycle is not None:
                today[(root, choice)] = (quest, cycle)
        graph = dict.fromkeys(today, 0)
        npc_dialogue.add_native_exits(graph, nodes, {root})
        session = npc_dialogue.DialogueSession(
            nodes,
            graph,
            authorize_choice=lambda item: (root, item["id"]) in graph,
        )
        owner = character["id"], character["account_id"]

        def authorize(speaker, node):
            current = provider()
            return (
                (current["id"], current["account_id"]) == owner
                and (speaker, node) == (actor, root)
                and npc_world.nearby(current, row)
            )

        packet = session.open(root, actor, authorize)
    else:
        session, packet = npc_world.begin(provider, lambda: (row,), actor, action)
        base_speaker, base_choice = session.authorize_speaker, session.authorize_choice
        extra = {}
        for quest, (offer, confirmation) in DONALANGELO_REPLIES.items():
            if quest not in journal["running"]:
                continue
            extra[offer] = confirmation[0]
            extra[confirmation] = 0
            today[confirmation] = (quest, None)
        session.graph.update(extra)
        ids = {choice for _, choice in extra}
        continuation_nodes = {target for target in extra.values() if target}
        session.authorize_speaker = lambda speaker_id, node_id: base_speaker(
            speaker_id, root if node_id in continuation_nodes else node_id
        )
        session.authorize_choice = lambda choice: choice["id"] in ids or base_choice(
            choice
        )
    for node, choice in session.graph:
        if not any(item["id"] == choice for item in session.nodes[node]["choices"]):
            raise ValueError("The installed Spring dialogue changed")
    session.spring_offer = (
        (character["id"], character["account_id"], generation),
        actor,
        today,
    )
    return session, packet


def _request(state):
    if state.opcode == npc_dialogue.CHOICE_REQUEST:
        context = getattr(state.npc_dialogue_session, "spring_offer", None)
        if context is not None:
            return context[1], npc_dialogue.decode_request(state.opcode, state.body)
    elif state.opcode == npc_world.INTERACTION_REQUEST and len(state.body) == 16:
        actor, action = npc_world.decode_interaction(state.body)
        if (actor, action) in ((KATRINA, 821), (DONALANGELO, 346)):
            return actor, None
    elif state.opcode == npc_dialogue.OPEN_REQUEST and len(state.body) == 13:
        request = npc_dialogue.decode_request(state.opcode, state.body)
        if request["speaker_type"] == npc_dialogue.NPC_SPEAKER and (
            request["speaker_id"],
            request["node_id"],
        ) in ((KATRINA, 3786), (DONALANGELO, 2136)):
            return request["speaker_id"], None
    return None


def handle(app):
    state, runtime = app.state, app.runtime
    incoming = _request(state)
    if incoming is None:
        return False
    actor, request = incoming
    from wakfu_server.simple_item_actions import _idle

    store = runtime.STORE
    now_ms = int(store.now().timestamp() * 1000)
    if (
        request is None
        and actor == DONALANGELO
        and (
            state.character is None
            or state.character.get("map_id") != 546
            or not spring_missions.available(state.character, now_ms)
        )
    ):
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
        raise ValueError("Finish your current action before the Spring conversation")
    owner, account, generation = (
        state.character["id"],
        state.account_id,
        state.generation,
    )
    old = state.npc_dialogue_session
    previous = None
    with runtime.POSITIONS.account_barrier(account):
        runtime.flush_positions(account_id=account)
        try:
            with store.connection() as db:
                db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
                store.lock_character(db, account, generation, owner, selected=True)
                character = store.character(account, owner, db)
                now = store.now()
                now_ms = int(now.timestamp() * 1000)
                if not spring_missions.available(character, now_ms):
                    raise ValueError("The Spring event is closed")
                journal = storage.load_locked(db, owner)
                if (
                    request is None
                    and actor == DONALANGELO
                    and (
                        1712 not in journal["completed"]
                        or (
                            1713 in journal["completed"]
                            and 1728 not in journal["running"]
                        )
                    )
                ):
                    return False
                rows = spring_missions.definitions(db)
                row, action = _source(db, actor)
                if (
                    rows is None
                    or character["hp"] <= 0
                    or not npc_world.nearby(character, row)
                ):
                    raise ValueError(
                        "The Spring speaker is unavailable or out of range"
                    )
                _idle(db, owner, now)
                if request is None:
                    quest = 1710 if actor == KATRINA else 1713
                    journal, packets = spring_missions.start(
                        db,
                        character,
                        journal,
                        rows[quest],
                        now_ms,
                        source=f"NPC:{row['reference_id']}",
                    )
                    session, packet = _begin(
                        db,
                        character,
                        journal,
                        rows,
                        row,
                        action,
                        now_ms,
                        generation,
                        lambda: state.character,
                    )
                    packets.append(packet)
                else:
                    session = old
                    identity, _, offers = session.spring_offer
                    if identity != (owner, account, generation):
                        raise ValueError("The Spring dialogue changed owner")
                    chosen = request["node_id"], request["choice_id"]
                    previous = (
                        session.node_id,
                        session.speaker_id,
                        session.authorize_speaker,
                        session.previous_choice_id,
                    )
                    packet = session.choose(**request)
                    packets = []
                    if chosen in offers:
                        quest, cycle = offers[chosen]
                        if quest in spring_missions.DAILIES:
                            packets = spring_missions.accept_daily(
                                db, character, journal, rows[quest], now_ms, cycle
                            )
                        else:
                            packets = spring_missions.donalangelo(
                                db, store, character, journal, rows, quest, now_ms
                            )
                    if packet is not None:
                        packets.append(packet)
        except BaseException:
            if previous is not None:
                (
                    session.node_id,
                    session.speaker_id,
                    session.authorize_speaker,
                    session.previous_choice_id,
                ) = previous
            raise
        if request is None and old is not None:
            old.close()
        state.npc_dialogue_session = session if session.node_id is not None else None
        app.publish_settled_quest_packets(packets)
    return True
