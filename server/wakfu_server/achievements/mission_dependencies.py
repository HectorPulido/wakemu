"""Propagate explicitly reviewed child-quest completions to parent objectives.

The native client does not encode these edges in the objective prerequisites;
the links must therefore be published from independent evidence.  Call this
inside the transaction that records a qualified objective or quest completion.
"""

from . import native_effective_eligibility

from copy import deepcopy
import struct

from .mission_progress import advance_objective

# Rii's localized objective names match the respective native quest names.
# These are reconstructed links, not recovered original server scripts.
RII_LINKS = (
    (5160, 10616, 5143),
    (5160, 10617, 5145),
    (5160, 10618, 5155),
    (5160, 10619, 5156),
    (5160, 10622, 5146),
)


def _dependency_packet_order(packets, definitions, links):
    """Publish a completed child before its dependent parent's objective.

    Native Rii final settlement publishes 10611, completion 5143, then 10616.
    Flattening every objective ahead of every completion makes the parent HUD
    evaluate its child prerequisite before the client knows that child finished.
    Preserve non-fact packets and use a stable causal order for fact packets.
    """
    facts = {}
    slots = []
    for index, (opcode, body) in enumerate(packets):
        if (opcode, len(body)) not in ((13832, 12), (13422, 20)):
            continue
        identity = struct.unpack_from(">i", body, 8)[0]
        facts[(opcode, identity)] = index
        slots.append(index)
    dependencies = {index: set() for index in slots}
    linked = False
    for _parent, objective, child in links:
        target = facts.get((13832, objective))
        source = facts.get((13422, child))
        if target is not None and source is not None:
            dependencies[target].add(source)
            linked = True
    if not linked:
        return packets
    for mission, definition in definitions.items():
        completion = facts.get((13422, mission))
        if completion is None or not isinstance(definition, dict):
            continue
        for objective in definition.get("cjJ") or ():
            source = facts.get((13832, objective.get("d")))
            if source is not None:
                dependencies[completion].add(source)
    remaining, ordered, done = list(slots), [], set()
    while remaining:
        ready = next(
            (index for index in remaining if dependencies[index] <= done), None
        )
        if ready is None:
            raise ValueError("Cyclic mission dependency publication")
        remaining.remove(ready)
        ordered.append(packets[ready])
        done.add(ready)
    result = list(packets)
    for index, packet in zip(slots, ordered):
        result[index] = packet
    return result


def reconcile(state, definitions, links, *, character, store, now_ms):
    """Return state, reward intents, new objectives and completed parents.

    A child already completed before its parent's prerequisite is also applied
    when this function is called after that prerequisite changes. No parent is
    activated, and unrelated parents or incomplete children are untouched.
    """
    from wakfu_server import dungeon_criteria
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    links = tuple(links)
    targets = set()
    for link in links:
        if (
            not isinstance(link, tuple)
            or len(link) != 3
            or any(type(value) is not int or value <= 0 for value in link)
        ):
            raise ValueError("Invalid mission dependency")
        parent, objective_id, child = link
        if parent == child or (parent, objective_id, child) in targets:
            raise ValueError("Conflicting mission dependency")
        targets.add((parent, objective_id, child))
        definition = definitions.get(parent)
        child_definition = definitions.get(child)
        if (
            not isinstance(definition, dict)
            or definition.get("d") != parent
            or definition.get("native_class") != "aJM"
            or definition.get("aqb") is not False
            or not isinstance(child_definition, dict)
            or child_definition.get("d") != child
            or child_definition.get("native_class") != "aJM"
            or not isinstance(definition.get("cjJ"), list)
            or sum(row.get("d") == objective_id for row in definition["cjJ"]) != 1
        ):
            raise ValueError("Mission dependency differs from native definitions")
        objective = next(row for row in definition["cjJ"] if row["d"] == objective_id)
        if objective.get("ckf"):
            raise ValueError("Mission dependency has unsupported native counters")

    current = deepcopy(state)
    all_intents, all_objectives, all_completed = [], [], []
    while True:
        changed = False
        for parent, objective_id, child in links:
            if (
                parent not in current["running"]
                or child not in current["completed"]
                or objective_id in current["objectives"]
            ):
                continue
            definition = definitions[parent]
            objective = next(
                row for row in definition["cjJ"] if row["d"] == objective_id
            )
            queries = queries_from_state(current)
            try:
                start = objective["ckc"]
                if (parent, objective_id) == (4280, 8909):
                    from .mission_branches import dependency_gate

                    start = dependency_gate(definition, objective)
                eligible = all(
                    dungeon_criteria.evaluate(
                        store,
                        criterion,
                        character=character,
                        queries=queries,
                        now_ms=now_ms,
                    )
                    for criterion in (
                        native_effective_eligibility.criterion(definition),
                        start,
                        objective["cke"],
                    )
                )
            except (ValueError, NotImplementedError, KeyError):
                # Unknown native conditions cannot block the source event.
                continue
            if not eligible:
                continue
            current, intents, added, completed = advance_objective(
                current,
                definition,
                objective_id,
                character=character,
                store=store,
                now_ms=now_ms,
            )
            all_intents.extend(intents)
            all_objectives.extend(added)
            all_completed.extend(completed)
            changed = changed or bool(added)
        if not changed:
            return current, all_intents, all_objectives, all_completed


def settle(
    db,
    store,
    character,
    before,
    planned,
    definitions,
    links,
    *,
    now_ms,
    publish_completions=True,
    reward_cycles=None,
):
    """Commit a qualified producer's plan together with dependent objectives.

    ``planned`` is the four-tuple returned by a producer that already checked
    its own owner, event receipt, inventory and native conditions. The caller
    owns that transaction and must not publish a separate progress packet for
    the same plan. Nothing in this API authorizes an event or activates a quest.
    Rewards remain lifetime-once unless the trusted recurring producer passes
    an exact accepted cycle for the matching native definition.
    """
    from . import rewards, storage, wire
    from .service import _owner, drain_rewards

    _owner(db, character)
    if not isinstance(planned, tuple) or len(planned) != 4:
        raise ValueError("Invalid mission settlement plan")
    links = tuple(links)
    after, intents, objectives, completed = planned
    after, extra_intents, extra_objectives, extra_completed = reconcile(
        after, definitions, links, character=character, store=store, now_ms=now_ms
    )
    intents = list(intents) + extra_intents
    objectives = list(objectives) + extra_objectives
    completed = list(completed) + extra_completed
    reward_cycles = {} if reward_cycles is None else dict(reward_cycles)
    if any(
        type(identity) is not int
        or identity <= 0
        or type(cycle) is not int
        or cycle < 0
        for identity, cycle in reward_cycles.items()
    ):
        raise ValueError("Invalid recurring mission reward cycle authority")
    for identity, cycle in reward_cycles.items():
        receipt = db.execute(
            "SELECT cycle_index FROM character_recurring_mission_cycles "
            "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s",
            (character["id"], identity, cycle),
        ).fetchone()
        if receipt is None:
            raise ValueError("Recurring reward cycle lacks accepted mission authority")
    fresh_rewards = set()
    for identity, reward in intents:
        rewards.validate(reward)
        cycle = reward_cycles.get(identity)
        cycle_key = "once" if cycle is None else f"cycle:{cycle}"
        if not storage.claim_reward(
            db, character["id"], identity, cycle_key, reward["d"], reward
        ):
            raise ValueError("Mission reward already claimed before completion")
        fresh_rewards.add((identity, cycle_key, str(reward["d"])))
    if completed and reward_cycles:
        for identity, cycle in reward_cycles.items():
            if identity in completed:
                db.execute(
                    "UPDATE character_recurring_mission_cycles "
                    "SET completed_at_ms=coalesce(completed_at_ms,%s) "
                    "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s "
                    "AND completed_at_ms IS NULL",
                    (now_ms, character["id"], identity, cycle),
                )
    storage.store(db, character["id"], after)
    packets = wire.changes(
        character["id"],
        before,
        after,
        objectives,
        completed,
        now_ms,
        definitions=definitions,
    )
    packets = _dependency_packet_order(packets, definitions, links)
    packets.extend(drain_rewards(db, store, character, notice_for=fresh_rewards))
    if publish_completions and completed:
        from . import mission_toolkit

        # A linked achievement may defer its own items in the same turn-in.
        for packet in mission_toolkit.settle_completions(
            db, store, character, completed
        ):
            if packet != wire.BAG_REWARD_NOTICE or packet not in packets:
                packets.append(packet)
        after = storage.load_locked(db, character["id"])
        objectives = sorted(
            set(objectives) | (set(after["objectives"]) - set(before["objectives"]))
        )
        completed = sorted(
            set(completed) | (set(after["completed"]) - set(before["completed"]))
        )
    return {
        "state": after,
        "packets": packets,
        "new_objectives": objectives,
        "completed": completed,
    }
