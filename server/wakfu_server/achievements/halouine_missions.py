"""Source-qualified, calendar-bound Al Howin conversations.

The caller owns selection and dialogue lifetime, supplies the locked published
speaker and its reviewed placement digest, and retains the offer cycle in the
server session. This adapter has no effect on the year-round Witch's Lair.
"""

from copy import deepcopy
from dataclasses import dataclass
import struct

from wakfu_server.maps import transport_criteria

from . import conversation, mission_progress, recurring_missions, recurring_turnin
from . import storage, wire
from .conversation_turnin import TurnInRequirement


CALENDAR = "(IsAfter(16,10,2026,10,00,00) and IsBefore(03,11,2026,10,00,00))"
WINDOW = f"GetRealLevel() >= 10 and {CALENDAR}"
DEFINITION_HASHES = {
    631: "fdf9c3aa9e490b41a43ce886f5b5e8ffd7520154b6975c18d5cd0b10c5f7cd46",
    1579: "f2fbc94c557428eec9fa7f631468a5ddc5b0f062f1a4530d387821beb3efb0ec",
    1580: "191e2c9c52c93e2285c56ed035c85b9f80cda667f0fe214ff5ac2d2d21529155",
    1581: "b28de8c472f59cca7f49a9c52047c111417e6d08187cac5a5a9550d6ec5ea8f1",
    4289: "99670743e9fe9b248ed1f547127ccb27d9474cb2114869f7d5a29489a2672eb0",
    4290: "e56fdbff6e6c42cc69e0e44a208d2006c562b35f3f444552d78ce789c8fa7859",
}


@dataclass(frozen=True)
class DialogueEdge:
    quest: int
    objective: int
    operation: str
    payment: tuple[TurnInRequirement, ...] = ()
    prerequisite: int | None = None


# Ordered authentic terminal choices. The caller projects the surrounding
# conversation and must authorize each terminal through its issued session.
EDGES = {
    (2073, 239, 1930, 4147): DialogueEdge(631, 1373, "introduction"),
    (2756, 417, 2286, 5500): DialogueEdge(1579, 2965, "accept"),
    (2756, 417, 2284, 5490): DialogueEdge(
        1579, 2965, "deliver", (TurnInRequirement(17690, 3),)
    ),
    (2756, 417, 2287, 5501): DialogueEdge(1580, 2966, "accept"),
    (2756, 417, 2284, 5491): DialogueEdge(
        1580, 2966, "deliver", (TurnInRequirement(17691, 3),)
    ),
    (2756, 417, 2285, 5499): DialogueEdge(1581, 2967, "accept"),
    (2756, 417, 2284, 5489): DialogueEdge(
        1581,
        2967,
        "deliver",
        tuple(TurnInRequirement(reference, 10) for reference in (17689, 17695, 17696)),
    ),
    (2756, 417, 4405, 10795): DialogueEdge(4289, 8916, "story"),
    (4865, 1045, 4409, 10803): DialogueEdge(4289, 8918, "story", prerequisite=8916),
    (2756, 417, 4411, 10805): DialogueEdge(4289, 8919, "story", prerequisite=8918),
    (2756, 417, 4413, 10807): DialogueEdge(
        4289, 8920, "story", (TurnInRequirement(26349, 50),), prerequisite=8919
    ),
    (2756, 417, 4406, 10797): DialogueEdge(4290, 8917, "accept"),
    (2756, 417, 2284, 10798): DialogueEdge(
        4290, 8917, "deliver", (TurnInRequirement(26349, 5),)
    ),
}


def _eligibility(character, state, edge, now_ms):
    return (
        (character.get("map_id"), character.get("instance_id")) == (527, 0)
        and transport_criteria.evaluate(WINDOW, character, now_ms=now_ms)
        and (edge.quest != 4290 or 4289 in state["completed"])
    )


def _cycle(db, character, state, edge):
    running = edge.quest in state["running"]
    completed = edge.quest in state["completed"]
    if edge.operation == "introduction":
        return None if completed else 0
    if edge.operation == "story":
        return (
            0
            if running
            and not completed
            and edge.objective not in state["objectives"]
            and (edge.prerequisite is None or edge.prerequisite in state["objectives"])
            else None
        )
    previous = recurring_turnin._last(db, character["id"], edge.quest)
    if previous is None:
        return 0 if edge.operation == "accept" and not (running or completed) else None
    cycle = previous["cycle_index"]
    if previous["completed_at_ms"] is None:
        return (
            cycle if edge.operation == "deliver" and running and not completed else None
        )
    if edge.operation == "accept" and completed and not running:
        return cycle + 1
    return None


def offer_cycle(db, character, state, edge_identity, *, now_ms):
    """Return the current server quote for one reviewed edge, or no offer."""
    edge = EDGES.get(edge_identity)
    if edge is None or not _eligibility(character, state, edge, now_ms):
        return None
    return _cycle(db, character, state, edge)


def _activate(state, quest_id):
    state["running"] = sorted(set(state["running"]) | {quest_id})
    mission_progress.auto_track(state, quest_id)


def start_soul_story(db, character, state, definition, *, now_ms):
    """Activate 4289 when its authenticated seasonal Katrina scene opens."""
    if (
        definition.get("d") != 4289
        or conversation._digest(definition) != DEFINITION_HASHES[4289]
        or not _eligibility(character, state, EDGES[(2756, 417, 4405, 10795)], now_ms)
    ):
        raise ValueError("The Al Howin investigation is unavailable")
    if 4289 in state["running"] or 4289 in state["completed"]:
        return state, []
    after = deepcopy(state)
    _activate(after, 4289)
    if not storage.record_event(
        db,
        character["id"],
        "halouine:4289:opening",
        {
            "kind": "halouine_investigation",
            "character_id": character["id"],
            "source": [527, 2756, 417],
        },
    ):
        raise ValueError("Al Howin investigation receipt lacks its journal")
    storage.store(db, character["id"], after)
    return after, wire.changes(
        character["id"], state, after, [], [], now_ms, definitions={4289: definition}
    )


def settle(
    db,
    store,
    character,
    session,
    definition,
    speaker_row,
    *,
    placement_sha256,
    action_id,
    node_id,
    choice_id,
    offered_cycle,
):
    """Settle exactly the current authenticated edge inside the caller's transaction."""
    from wakfu_server.native_generic_rewards import _payment

    from .service import _owner, drain_rewards

    edge_identity = speaker_row["reference_id"], action_id, node_id, choice_id
    edge = EDGES.get(edge_identity)
    if edge is None or type(offered_cycle) is not int or offered_cycle < 0:
        raise ValueError("Missing qualified Al Howin offer")
    digest = DEFINITION_HASHES[edge.quest]
    if conversation._digest(definition) != digest:
        raise ValueError("The installed Al Howin definition changed")
    _owner(db, character)
    binding = conversation.QualifiedConversation(
        edge.quest, edge.objective, *edge_identity, placement_sha256, digest
    )
    fact = conversation.authorize_fact(
        character,
        speaker_row,
        session,
        binding,
        definition,
        node_id=node_id,
        choice_id=choice_id,
    )
    before = storage.load_locked(db, character["id"])
    now_ms = int(store.now().timestamp() * 1000)
    if not _eligibility(character, before, edge, now_ms):
        raise ValueError("Al Howin is unavailable for this character")
    if _cycle(db, character, before, edge) != offered_cycle:
        return dict(applied=False, packets=[], completed=[], new_objectives=[])

    after = deepcopy(before)
    packets, intents, objectives, completed = [], [], [], []
    baseline = before
    already_reset = ()
    reward_cycle = "once"
    if edge.operation == "accept":
        if offered_cycle:
            baseline = recurring_missions.reset(before, definition)
            baseline["recent"] = [
                entry for entry in baseline["recent"] if entry["id"] != edge.quest
            ]
            after = deepcopy(baseline)
            already_reset = (edge.quest,)
            packets.append((13205, struct.pack(">qi", character["id"], edge.quest)))
        _activate(after, edge.quest)
        db.execute(
            "INSERT INTO character_recurring_mission_cycles "
            "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES (%s,%s,%s,%s)",
            (character["id"], edge.quest, offered_cycle, now_ms),
        )
    else:
        if edge.operation == "introduction" and edge.quest not in after["running"]:
            _activate(after, edge.quest)
            packets.extend(
                wire.changes(
                    character["id"],
                    before,
                    after,
                    [],
                    [],
                    now_ms,
                    definitions={edge.quest: definition},
                )
            )
            baseline = after
        after, intents, objectives, completed = mission_progress.advance_objective(
            after,
            definition,
            edge.objective,
            character=character,
            store=store,
            now_ms=now_ms,
        )
        if not objectives:
            return dict(applied=False, packets=[], completed=[], new_objectives=[])
        if edge.payment:
            payer = character
            for item in edge.payment:
                payer, item_packets, _ = _payment(
                    db,
                    store,
                    payer,
                    {"group_cod": item.reference, "group_coe": item.quantity},
                )
                packets.extend(item_packets)
        if edge.operation == "deliver":
            reward_cycle = f"cycle:{offered_cycle}"
            db.execute(
                "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
                "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s",
                (now_ms, character["id"], edge.quest, offered_cycle),
            )
    event_key = f"halouine:{edge.quest}:{offered_cycle}:{edge.operation}"
    if edge.operation == "story":
        event_key += f":{edge.objective}"
    fact.update(
        cycle=offered_cycle,
        operation=edge.operation,
        items=[
            {"reference": item.reference, "quantity": item.quantity}
            for item in edge.payment
        ],
    )
    if not storage.record_event(db, character["id"], event_key, fact):
        raise ValueError("Al Howin dialogue receipt lacks its journal transition")
    for quest, reward in intents:
        storage.claim_reward(
            db, character["id"], quest, reward_cycle, reward["d"], reward
        )
    storage.store(db, character["id"], after)
    packets.extend(
        wire.changes(
            character["id"],
            baseline,
            after,
            objectives,
            completed,
            now_ms,
            definitions={edge.quest: definition},
            already_reset=already_reset,
        )
    )
    if 631 in completed:
        from . import halouine_witch_quest

        _, opening = halouine_witch_quest.activate(db, character, after, now_ms=now_ms)
        packets.extend(opening)
    if completed:
        packets.extend(drain_rewards(db, store, character))
    return dict(
        applied=True,
        packets=packets,
        completed=completed,
        new_objectives=objectives,
    )
