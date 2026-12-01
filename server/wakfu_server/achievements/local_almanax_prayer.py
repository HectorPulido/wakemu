"""Local settlement for the installed Almanax altar's terminal prayer choice.

The installed client supplies the actor and reply. The settlement and exact
temple position are local reconstructions and require explicit publication.
"""

import struct

from . import lifecycle, recurring_missions, rewards, storage, wire
from .recurring_turnin import _last
from .service import drain_rewards

ALTAR, ACTION, NODE, CHOICE = 2028, 230, 1889, 6129
ACTOR, TEMPLE, POSITION = -2251799893492028, 749, (5, 4, 0)
PLACEMENT = dict(
    actor_id=ACTOR,
    reference_id=ALTAR,
    map_id=TEMPLE,
    instance_id=0,
    x=POSITION[0],
    y=POSITION[1],
    z=POSITION[2],
    direction=3,
    dialogue_root=NODE,
    action_ids=[ACTION],
    interaction_range=2,
    enabled=True,
    provenance="local_almanax_altar_2028_on_reviewed_temple_floor_v1",
)
DAILY, PRAYER = 5259, 10934
MILESTONE, MILESTONE_OBJECTIVE, PRAYER_COUNTER = 4249, 8764, "695"
MINIMUM_LEVEL, PRAYER_THRESHOLD = 10, 50
CYCLE_POLICY = "fixed_native_anchor_v1"
DEFINITION_HASHES = {
    DAILY: "dce6e8ef7d93bce15a7b66e0eada16bf5e8063ab2c037bfe4f943284ed2b0fe4",
    MILESTONE: "75886e090afd4cc88328073085b5154e89644d9b9bbc9a0c436cf9ddc7987e79",
}


def _definitions(db):
    from .source_quest_encounters import digest

    definitions = lifecycle._native(db, DEFINITION_HASHES)
    if {
        identity: digest(row) for identity, row in definitions.items()
    } != DEFINITION_HASHES:
        raise ValueError("The installed Almanax quest definitions changed")
    return definitions


def qualified_placement(row):
    return (
        row is not None
        and row.get("native_capture_id") is None
        and all(row.get(field) == value for field, value in PLACEMENT.items())
    )


def _placement(db):
    return db.execute(
        "SELECT * FROM world_dialogue_npcs WHERE actor_id=%s AND enabled FOR SHARE",
        (ACTOR,),
    ).fetchone()


def publish(db):
    """Explicit local publication. The two shared readers create no actors."""
    from psycopg.types.json import Jsonb
    from wakfu_server import generic_transports, npc_dialogue, npc_world, world_static
    from wakfu_server.actor_approach import approach_path
    from wakfu_server.combat_geometry import published_geometry

    _definitions(db)
    catalog = npc_dialogue.catalog()
    npc_world.validate_placements((PLACEMENT,), catalog)
    if catalog["node_index"][NODE]["choices"] != [_prayer_choice()]:
        raise ValueError("The installed Almanax prayer reply changed")
    (entry,) = [
        row
        for row in generic_transports.source(1089, 26907)["destinations"]
        if row["destination_id"] == 1449 and row["map_id"] == TEMPLE
    ]
    arrival = tuple(entry[axis] for axis in "xyz")
    geometry = published_geometry(TEMPLE)
    approach = (4, 4, 0)
    if POSITION not in geometry.cells or any(
        tuple(row[axis] for axis in "xyz") == POSITION
        for row in world_static.objects(TEMPLE)
    ):
        raise ValueError("The local Almanax altar overlaps another temple object")
    approach_path(geometry, arrival, lambda cell: cell == approach, blocked=(POSITION,))
    approach_path(geometry, approach, lambda cell: cell == arrival, blocked=(POSITION,))
    db.execute(
        "INSERT INTO world_dialogue_npcs "
        "(actor_id,reference_id,map_id,instance_id,x,y,z,direction,dialogue_root,action_ids,interaction_range,enabled,provenance) "
        "VALUES(%(actor_id)s,%(reference_id)s,%(map_id)s,%(instance_id)s,%(x)s,%(y)s,%(z)s,%(direction)s,"
        "%(dialogue_root)s,%(action_ids)s,%(interaction_range)s,%(enabled)s,%(provenance)s) "
        "ON CONFLICT(actor_id) DO NOTHING",
        dict(PLACEMENT, action_ids=Jsonb([ACTION])),
    )
    if not qualified_placement(_placement(db)):
        raise ValueError(
            "The Almanax altar placement conflicts with the local publication"
        )


def _prayer_choice():
    return dict(id=CHOICE, type=10, criteria="", native_cmW=False)


def _verify_edge(session, action_id, node_id, choice_id):
    if (
        (action_id, node_id, choice_id) != (ACTION, NODE, CHOICE)
        or getattr(session, "almanax_action_id", None) != ACTION
        or session.node_id != NODE
        or session.speaker_id is None
        or (NODE, CHOICE) not in session.graph
        or session.graph[NODE, CHOICE] not in (None, 0)
        or not session.authorize_speaker(session.speaker_id, NODE)
    ):
        raise ValueError("An offered Almanax prayer choice is required")
    node = session.nodes.get(NODE)
    if (
        node is None
        or node.get("criteria") != ""
        or node.get("choices") != [_prayer_choice()]
        or not session.authorize_node(node)
        or not session.authorize_choice(node["choices"][0])
    ):
        raise ValueError("The installed Almanax prayer reply changed")


def _verify_altar(character, altar, speaker_id):
    from wakfu_server import npc_world

    if (
        character is None
        or character["level"] < MINIMUM_LEVEL
        or character["hp"] <= 0
        or speaker_id != ACTOR
        or not qualified_placement(altar)
        or not npc_world.nearby(character, altar)
    ):
        raise ValueError("Only an eligible owner beside the Almanax altar may pray")


def _finish_prayer(activated, daily, milestone, cycle, now_ms):
    after, entitlements, changed = recurring_missions.finish(
        activated,
        daily,
        PRAYER,
        now_ms=now_ms,
        accepted_cycle=cycle,
        policy=CYCLE_POLICY,
    )
    if not changed:
        raise ValueError("Almanax daily objective has no matching prayer receipt")
    count = after["variables"].get(PRAYER_COUNTER, 0) + 1
    if count >= 2**63:
        raise ValueError("Almanax prayer counter overflow")
    after["variables"][PRAYER_COUNTER] = count
    objectives, completed = [PRAYER], [DAILY]
    claims = [(DAILY, f"cycle:{cycle}", reward) for reward in entitlements]
    if count >= PRAYER_THRESHOLD and MILESTONE not in after["completed"]:
        after["objectives"] = sorted(set(after["objectives"]) | {MILESTONE_OBJECTIVE})
        after["completed"] = sorted(set(after["completed"]) | {MILESTONE})
        for field in ("running", "tracking"):
            after[field] = [value for value in after[field] if value != MILESTONE]
        after["completion_dates"][str(MILESTONE)] = now_ms
        after["recent"] = (after["recent"] + [dict(id=MILESTONE, date_ms=now_ms)])[
            -255:
        ]
        if MILESTONE_OBJECTIVE not in activated["objectives"]:
            objectives.append(MILESTONE_OBJECTIVE)
        completed.append(MILESTONE)
        claims.extend((MILESTONE, "once", reward) for reward in milestone["cjK"])
    return after, claims, objectives, completed


def settle(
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
    """Consume an authenticated dialogue choice in the selected owner's transaction.

    The caller must publish the authorized placement and set
    ``session.almanax_action_id`` on the authenticated action 230 opening.
    """
    db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
    store.lock_character(db, account_id, generation, character_id, selected=True)
    _verify_edge(session, action_id, node_id, choice_id)
    character = store.character(account_id, character_id, db)
    altar = _placement(db)
    _verify_altar(character, altar, session.speaker_id)
    definitions = _definitions(db)
    daily, milestone = definitions[DAILY], definitions[MILESTONE]
    now_ms = int(store.now().timestamp() * 1000)
    cycle = recurring_missions.cycle_index(daily, now_ms, policy=CYCLE_POLICY)
    previous = _last(db, character_id, DAILY)
    previous_cycle = None if previous is None else previous["cycle_index"]
    key = f"local-almanax-prayer:{cycle}"
    if previous_cycle == cycle and previous["completed_at_ms"] is not None:
        choice = session.choose(node_id, choice_id)
        return [choice, *drain_rewards(db, store, character)]

    before = storage.load_locked(db, character_id)
    activated, _, accepted = recurring_missions.begin(
        before, daily, now_ms=now_ms, previous_cycle=previous_cycle, policy=CYCLE_POLICY
    )
    if MILESTONE not in (*activated["running"], *activated["completed"]):
        activated["running"] = sorted((*activated["running"], MILESTONE))
    after, claims, objectives, completed = _finish_prayer(
        activated, daily, milestone, cycle, now_ms
    )
    if not storage.record_event(
        db,
        character_id,
        key,
        dict(
            kind="local_almanax_prayer_v1",
            owner=character_id,
            cycle=cycle,
            actor_id=session.speaker_id,
            reference_id=ALTAR,
            map_id=character["map_id"],
            action_id=ACTION,
            node_id=NODE,
            choice_id=CHOICE,
            definition_id=DAILY,
            objective_id=PRAYER,
        ),
    ):
        raise ValueError("Almanax prayer receipt has no matching daily completion")
    packets = []
    if accepted:
        db.execute(
            "INSERT INTO character_recurring_mission_cycles "
            "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES(%s,%s,%s,%s)",
            (character_id, DAILY, cycle, now_ms),
        )
        if previous_cycle is not None:
            packets.append((13205, struct.pack(">qi", character_id, DAILY)))
            before = recurring_missions.reset(before, daily)
    packets.extend(
        wire.changes(
            character_id, before, activated, [], [], now_ms, definitions=definitions
        )
    )
    for identity, reward_cycle, reward in claims:
        rewards.validate(reward)
        if not storage.claim_reward(
            db, character_id, identity, reward_cycle, reward["d"], reward
        ):
            raise ValueError(
                "Almanax reward was already claimed before the qualifying prayer"
            )
    updated = db.execute(
        "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
        "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s AND completed_at_ms IS NULL",
        (now_ms, character_id, DAILY, cycle),
    )
    if updated.rowcount != 1:
        raise ValueError("Almanax prayer lost its accepted cycle")
    storage.store(db, character_id, after)
    packets.extend(
        wire.changes(
            character_id,
            activated,
            after,
            objectives,
            completed,
            now_ms,
            definitions=definitions,
        )
    )
    packets.extend(drain_rewards(db, store, character))
    packets.append(session.choose(node_id, choice_id))
    return packets


def handle(app):
    """Receive only the published altar's ordinary action and genuine reply."""
    from wakfu_server import npc_dialogue, npc_world

    state, runtime = app.state, app.runtime
    session = state.npc_dialogue_session
    opening = (
        state.opcode == npc_world.INTERACTION_REQUEST
        and len(state.body) == 16
        and npc_world.decode_interaction(state.body) == (ACTOR, ACTION)
    )
    choosing = (
        state.opcode == npc_dialogue.CHOICE_REQUEST
        and getattr(session, "almanax_action_id", None) == ACTION
    )
    if not opening and not choosing:
        return False
    from wakfu_server.simple_item_actions import _idle

    character = state.character
    if (
        character is None
        or not state.loaded
        or state.fight is not None
        or state.spectator_session is not None
        or state.bag_session is not None
        or state.environment_ticket is not None
        or app.environment_blocked()
    ):
        raise ValueError("Finish your current action before praying")
    store = runtime.STORE
    owner = character["id"]
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(account_id=state.account_id)
        with store.connection() as db:
            if opening:
                placement = _placement(db)
                if not qualified_placement(placement):
                    return False
                db.execute(
                    "SELECT id FROM accounts WHERE id=%s FOR UPDATE",
                    (state.account_id,),
                )
                store.lock_character(
                    db, state.account_id, state.generation, owner, selected=True
                )
                _idle(db, owner, store.now())
                current = store.character(state.account_id, owner, db)
                _verify_altar(current, placement, ACTOR)
                session, opening_packet = npc_world.begin(
                    lambda: state.character,
                    lambda: (placement,),
                    ACTOR,
                    ACTION,
                )
                session.almanax_action_id = ACTION
                packets = [opening_packet]
            else:
                packets = settle(
                    db,
                    store,
                    state.account_id,
                    state.generation,
                    owner,
                    session,
                    action_id=ACTION,
                    **npc_dialogue.decode_request(state.opcode, state.body),
                )
        if opening:
            prior = state.npc_dialogue_session
            if prior is not None:
                prior.close()
            state.npc_dialogue_session = session
        elif session.node_id is None:
            state.npc_dialogue_session = None
        app.publish_settled_quest_packets(packets)
    return True
