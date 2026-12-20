"""Pinned native portal links within a story, including its physical departure.

The real native source/approach, literal endpoint, item predicates and earned
mechanical frontier remain authoritative. This never clears ordinary doors or
turns a client-selected destination into mission completion by itself.
"""

import struct

from wakfu_server import generic_transports, owned_story_controller as controller
from wakfu_server.dungeon_runtime_config import canonical_hash


def declarations(selected):
    links = selected.get("native_links", [])
    steps = {step["id"] for step in selected["steps"]}
    seen = set()
    if not isinstance(links, list):
        raise ValueError("Owned story native links must be explicit")
    for link in links:
        required = {"source_id", "destination_id", "requires"}
        held = link.get("held_item") if isinstance(link, dict) else None
        if (
            not isinstance(link, dict)
            or not required
            <= link.keys()
            <= required
            | {"requires_completed_quest", "held_item", "criterion", "resume_criterion"}
            or any(
                key in link
                and (not isinstance(link[key], str) or not link[key].strip())
                for key in ("criterion", "resume_criterion")
            )
            or (
                "held_item" in link
                and (
                    type(held) is not dict
                    or held.keys() != {"reference", "quantity"}
                    or type(held["reference"]) is not int
                    or not 0 < held["reference"] < 2**31
                    or type(held["quantity"]) is not int
                    or not 0 < held["quantity"] <= 32767
                )
            )
            or any(
                type(link.get(key)) is not int or link[key] <= 0
                for key in ("source_id", "destination_id")
            )
            or (
                "requires_completed_quest" in link
                and (
                    type(link["requires_completed_quest"]) is not int
                    or not 0 < link["requires_completed_quest"] < 2**31
                )
            )
            or not isinstance(link["requires"], list)
            or len(set(link["requires"])) != len(link["requires"])
            or not set(link["requires"]) <= steps
            or (link["source_id"], link["destination_id"]) in seen
        ):
            raise ValueError("Invalid or ambiguous owned native link")
        seen.add((link["source_id"], link["destination_id"]))
    return links


def validate_sources(selected, native):
    frozen = native.get("teleporters", {})
    for link in declarations(selected):
        source = generic_transports.source(selected["map_id"], link["source_id"])
        if source is None or source != frozen.get(str(link["source_id"])):
            raise ValueError("Owned native portal differs from its pinned source")
        choices = [
            row
            for row in source["destinations"]
            if row["destination_id"] == link["destination_id"]
        ]
        if (
            len(choices) != 1
            or choices[0]["cyZ"] >= 0
            or choices[0]["cyX"] != 0
            or choices[0]["native_altitude_walkable"] is not True
        ):
            raise ValueError("Owned native portal lost its exact native endpoint")
        target = choices[0]
        held = link.get("held_item")
        if held is None:
            if target["cyW"] != 0:
                raise ValueError("Owned native portal has an undeclared price")
        elif (
            target["map_id"] != selected["map_id"]
            or target["cof"] is not False
            or target["cyW"] != held["quantity"]
            or target["item_reference"] != held["reference"]
        ):
            raise ValueError("Owned native portal lost its exact reusable held item")


def selected_link(selected, body):
    if not isinstance(body, (bytes, bytearray, memoryview)) or len(body) != 17:
        raise ValueError("Malformed owned native portal request")
    source, destination, flag, mode = struct.unpack(">qiBi", body)
    rows = [
        row
        for row in declarations(selected)
        if (row["source_id"], row["destination_id"]) == (source, destination)
    ]
    if not rows:
        return None
    if (flag, mode) != (0, 2):
        raise ValueError("Unsupported owned native portal mode")
    return rows[0]


def _stadium_arrival(db, store, character, generation, target):
    """Record this native exit at its committed public endpoint before delivery."""
    from psycopg.types.json import Jsonb
    from wakfu_server.achievements import mission_toolkit

    saved = store.character(character["account_id"], character["id"], db)
    if (
        saved is None
        or saved["instance_id"] != 0
        or any(saved[k] != character[k] for k in ("id", "account_id"))
        or any(saved[k] != target[k] for k in ("map_id", "x", "y", "z"))
    ):
        raise ValueError("Cemetery exit did not reach the public stadium")
    packets = mission_toolkit.settle(
        db,
        store,
        saved,
        token=f"owned-native-exit:{character['instance_id']}:{target['destination_id']}",
        kind="transport_entered",
        reference=target["destination_id"],
    )
    if not packets:
        return
    updated = db.execute(
        "UPDATE dungeon_transition_outbox o SET mission_packets=o.mission_packets || %s "
        "FROM dungeon_instances d WHERE d.instance_id=%s AND o.instance_id=d.instance_id "
        "AND o.transition_revision=d.revision AND o.character_id=%s AND o.session_generation=%s "
        "AND o.transition_kind='exit' AND o.status='pending' "
        "AND o.source_map_id=%s AND o.source_instance_id=d.instance_id "
        "AND o.destination_instance_id=0 AND o.destination_map_id=%s "
        "AND o.destination_x=%s AND o.destination_y=%s AND o.destination_z=%s",
        (
            Jsonb([[opcode, payload.hex()] for opcode, payload in packets]),
            character["instance_id"],
            character["id"],
            generation,
            character["map_id"],
            saved["map_id"],
            saved["x"],
            saved["y"],
            saved["z"],
        ),
    )
    if updated.rowcount != 1:
        raise ValueError("Cemetery exit lost its pending stadium transition")


def travel(
    db, store, account_id, generation, character, body, *, source_allowed, in_fight
):
    from wakfu_server import (
        dungeon_criteria,
        dungeon_exit,
        owned_story_mechanics as mechanics,
    )
    from wakfu_server.owned_story_gameplay_states import has_state

    selected, completed = controller._scope(db, store, character)
    link = selected_link(selected, body)
    if link is None:
        return None
    if in_fight(character["id"]) is not False:
        raise ValueError("Leave combat before using a native story portal")
    native = mechanics.sources(selected)
    validate_sources(selected, native)
    source = generic_transports.source(character["map_id"], link["source_id"])
    target = next(
        row
        for row in source["destinations"]
        if row["destination_id"] == link["destination_id"]
    )
    if source_allowed(character, dict(source)) is not True:
        raise ValueError("Owned native portal is outside its exact original approach")
    if not set(link["requires"]) <= completed:
        resume = link.get("resume_criterion")
        if resume is None or not mechanics.allowed(db, store, character, resume):
            raise ValueError("Clear the blocking encounter before using this portal")
    required_quest = link.get("requires_completed_quest")
    if required_quest is not None:
        from wakfu_server.achievements import storage

        if required_quest not in storage.load_locked(db, character["id"])["completed"]:
            raise ValueError("Complete the required quest before using this portal")
    criterion = link.get("criterion")
    if criterion is not None and not mechanics.allowed(db, store, character, criterion):
        raise ValueError("The requirements for this story portal are not met")
    queries = {"HasState": lambda state: has_state(character, state)}
    held = link.get("held_item")
    # Discovery unlocks the conversation. Only the following quest permits
    # this exit, exactly as at the same public cemetery portal.
    stadium = selected["id"] == "old-bonta-cemetery-1034" and (
        character["map_id"],
        link["source_id"],
        link["destination_id"],
        target["map_id"],
    ) == (1034, 26233, 2374, 1035)
    check_quests = held is not None or stadium
    if check_quests:
        from wakfu_server.achievements import storage
        from wakfu_server.dungeon_achievement_authority import queries_from_state

        queries.update(queries_from_state(storage.load_locked(db, character["id"])))
    if held is not None:
        from wakfu_server.combat_inventory_date_conditions import (
            complete_owned_item_quantity,
        )

        if (
            complete_owned_item_quantity(character, (held["reference"],))
            < held["quantity"]
        ):
            raise ValueError("Owned native portal requires its actual held item")
    if not dungeon_criteria.evaluate(
        store,
        target["criterion"],
        character=character,
        queries=queries,
        bypass_mission_prerequisites=not check_quests,
    ):
        raise ValueError("Owned native portal item or world condition is not fulfilled")
    # Reviewed steps may identify the placed portal or its destination. Both
    # keys refer to this exact link, whose source, endpoint and approach were
    # checked above. Fail closed if a profile declares competing keys.
    references = {
        step["reference"]
        for step in selected["steps"]
        if step["kind"] == "native_travel"
        and step["reference"] in (link["source_id"], link["destination_id"])
    }
    if len(references) > 1:
        raise ValueError("Owned native portal has conflicting story references")
    reference = next(iter(references), link["destination_id"])
    outcome = controller._settle(
        db,
        store,
        character,
        selected,
        completed,
        kind="native_travel",
        reference=reference,
        evidence=dict(
            source_id=source["id"],
            destination_id=target["destination_id"],
            source_sha256=canonical_hash(source),
            source_position=[character[key] for key in ("x", "y", "z")],
        ),
        apply_effects=mechanics.executor(selected),
    )
    if target["map_id"] == character["map_id"]:
        direction = target["direction"]
        if type(direction) is int and direction == -1:
            # Native portals may preserve the source facing. The session has
            # already flushed and reloaded this character under its barrier.
            direction = character.get("direction")
        outcome["packets"].append(
            mechanics.move(
                db,
                character,
                [target[key] for key in ("x", "y", "z")],
                direction=direction,
            )
        )
        outcome["applied"] = True
        return dict(internal=True, outcome=outcome)
    from wakfu_server import owned_cinematic_continuations
    from wakfu_server.achievements import storage

    continuation = owned_cinematic_continuations.policy(selected)
    if (
        continuation is not None
        and owned_cinematic_continuations.recognizes(selected, body)
        and owned_cinematic_continuations.eligible(
            continuation, storage.load_locked(db, character["id"])
        )
    ):
        owned_cinematic_continuations.begin(
            db,
            store,
            account_id,
            generation,
            character["id"],
            body,
            source_allowed=source_allowed,
            in_fight=in_fight,
        )
        return dict(internal=False, outcome=outcome)
    destination = {key: target[key] for key in ("map_id", "x", "y", "z")}
    dungeon_exit._leave(
        store,
        account_id,
        generation,
        character["id"],
        in_fight=in_fight,
        destination_for=lambda *_: destination,
        _db=db,
    )
    if stadium:
        _stadium_arrival(db, store, character, generation, target)
    return dict(internal=False, outcome=outcome)


def handle_session(session, *, source_allowed, in_fight):
    """Use the existing position barrier and normal committed presentation path."""
    from wakfu_server.application import owned_story_dispatch

    state, runtime = session.state, session.runtime
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        with runtime.STORE.connection() as db:
            current = runtime.STORE.character(
                state.account_id, state.character["id"], db
            )
            result = travel(
                db,
                runtime.STORE,
                state.account_id,
                state.generation,
                current,
                state.body,
                source_allowed=source_allowed,
                in_fight=in_fight,
            )
            if result is None:
                raise ValueError("Owned native link changed before its transaction")
            presentation = (
                owned_story_dispatch._result(
                    db, runtime.STORE, current, result["outcome"]
                )
                if result["internal"]
                else None
            )
        runtime.POSITIONS.rebind_selected(
            state.account_id, state.generation, state.character["id"]
        )
        if presentation is not None:
            owned_story_dispatch.publish(session, presentation)
    if presentation is None:
        from wakfu_server.dungeon_transition_delivery import transition_quest_packets

        # The durable leave already rebound the destination. Publish committed
        # deltas directly; refreshing reward state against the stale source
        # character here would merge old coordinates into the new baseline.
        runtime.send_batch(
            state.connection,
            state.service,
            transition_quest_packets(result["outcome"]["packets"]),
        )
        session.deliver_dungeon_transitions(before_action=True)
    else:
        owned_story_dispatch.refresh_group(session)
    return True
