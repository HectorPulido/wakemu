"""Opt-in session bridge for native owned puzzles without ordinary fights."""

import struct
from uuid import uuid4

from wakfu_server import owned_object_trials as trials
from wakfu_server.owned_object_trial_effects import executor
from . import owned_world_light_dispatch

_CONTIGUOUS_COURSES = frozenset({"light_course", "stealth_course"})
_TRACKED_WALKS = _CONTIGUOUS_COURSES | {"sliding_tiles", "resource_course"}


def _configuration(db, character):
    if (
        not character.get("instance_id")
        or character.get("map_id") not in trials.trial_maps()
    ):
        return None
    from wakfu_server import dungeon_runtime

    marker = db.execute(
        "SELECT q.configuration->'topology'->'owned_object_trials' AS marker "
        "FROM dungeon_instances i JOIN dungeon_runtime_configurations q "
        "ON q.route_key=i.context_route_key AND q.policy_version=i.context_policy_version "
        "WHERE i.instance_id=%s",
        (character["instance_id"],),
    ).fetchone()
    if marker is None or marker["marker"] is None:
        return None
    return dungeon_runtime.configuration_for_instance(db, character["instance_id"])[1]


def initialize(db, session, resolved, *, store):
    """Initialize only native presentation; quests are never assigned here."""
    from wakfu_server import companions

    members = list(session["members"])
    if len(members) != 1 or companions.controlled_count(db, members):
        raise ValueError("Owned object context requires its one original owner")
    owner = db.execute(
        "SELECT account_id FROM characters WHERE id=%s", (members[0],)
    ).fetchone()
    if owner is None:
        raise ValueError("Owned object context owner no longer exists")
    character = store.character(owner["account_id"], members[0], db)
    selected, current = trials._scope(db, store, character)
    from wakfu_server import bilbyza_totem_trial

    phase = trials.optional_entry_phase(selected)
    if phase is not None:
        from wakfu_server import owned_physical_entry
        from wakfu_server.dungeon_achievement_authority import queries_from_state

        progress = trials.storage.load_locked(db, current["id"])
        if not owned_physical_entry.optional_phase_allowed(
            phase, queries_from_state(progress)
        ):
            raise ValueError("The private trial phase is no longer available")
    if selected["id"] == bilbyza_totem_trial.PROFILE:
        bilbyza_totem_trial.require_owner(db, current)
    trials.cancel_pending(db, current, selected)
    key = f'owned-object-trial:{selected["id"]}:{current["instance_id"]}:initialize'
    if (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (current["id"], key),
        ).fetchone()
        is not None
    ):
        return
    # Delivery occurs after normal bootstrap. Do not consume the global once
    # marker before an actual loaded owner can receive the native scene.
    trials.storage.record_event(
        db,
        current["id"],
        key,
        dict(
            schema=trials.SCHEMA,
            owner=current["id"],
            instance_id=current["instance_id"],
            state=trials.initial_state(selected),
            event=dict(kind="initialize"),
            presentation_due_ms=0,
        ),
    )


def _return_packets(topology, character, chunks):
    """Enable disabled, unconditional exterior returns in roomless trials."""
    from wakfu_server import (
        dungeon_object_states,
        generic_transports,
        owned_story_exits,
        world_scene_sync,
        world_static,
    )

    selected = topology.get("owned_object_trials")
    map_id = character["map_id"]
    if (
        not selected
        or selected["map_id"] != map_id
        or not character.get("instance_id")
        or topology.get("rooms")
        or topology.get("owned_story_controller")
    ):
        return []
    # Transfers and trial gates have their own progress and payment rules.
    reserved = {row["source_id"] for row in topology.get("owned_quest_transfers", ())}
    reserved.update(map(int, selected.get("travel_requirements", {})))
    packets = []
    for binding in topology.get("native_story_exits", ()):
        identity = binding["source_id"]
        if identity in reserved or binding.get("criterion") != "":
            continue
        # Field 2 offsets 9 and 10 are visibility and usability. Leave
        # hidden objects and already usable returns in their native state.
        if world_static.dynamic_state(map_id, identity)[9:11] != b"\x01\x00":
            continue
        source = generic_transports.source(map_id, identity)
        if source is None or len(source["destinations"]) != 1:
            continue
        if chunks is None:
            chunks = world_scene_sync.neighborhood(world_scene_sync.chunk(character))
        if world_scene_sync.chunk(source) not in chunks:
            continue
        owned_story_exits._native_binding_target(source, binding, map_id)
        packets.append(
            dungeon_object_states.state_packet(
                source,
                map_id=map_id,
                instance_id=character["instance_id"],
                visible=True,
                usable=True,
            )
        )
    return packets


def hydrate(session, *, chunks=None):
    state, runtime = session.state, session.runtime
    state.connection.owned_object_trials_active = False
    if (
        state.character is None
        or not state.loaded
        or not state.character.get("instance_id")
    ):
        return False
    with runtime.STORE.connection() as db:
        configuration = _configuration(db, state.character)
        if configuration is None:
            return False
        snapshot = trials.snapshot(db, runtime.STORE, state.character)
        selected = snapshot["policy"]
        packets = _passage_packets(
            db,
            runtime.STORE,
            state.character,
            selected,
            snapshot["state"],
            chunks=chunks,
            hydrating=True,
        )
        packets.extend(
            _return_packets(configuration["topology"], state.character, chunks)
        )
        state.connection.owned_object_trial_timer = any(
            row["kind"] == "light_course" for row in selected["trials"]
        )
        if state.connection.owned_object_trial_timer and chunks is not None:
            # A newly loaded chunk carries the original solid objects again.
            # Reapply only its gates, without replaying the countdown or lamps.
            from wakfu_server import owned_world_light_program, world_static

            visible = {
                row["id"]
                for row in world_static.objects(selected["map_id"])
                if tuple(map(int, row["chunk"].split("_"))) in chunks
            }
            for trial in selected["trials"]:
                if trial["kind"] != "light_course":
                    continue
                current = snapshot["state"]["trials"].get(trial["id"], {})
                effects = [
                    effect
                    for effect in owned_world_light_program.gate_effects(trial, current)
                    if effect["object_id"] in visible
                ]
                packets.extend(
                    executor(selected)(db, runtime.STORE, state.character, effects)
                )
        state.connection.owned_object_trial_poll_ms = 0
    state.connection.owned_object_trials_active = True
    if packets:
        runtime.send_batch(state.connection, state.service, packets)
    return True


def _publish(session, character, packets, *, refresh_story_rooms=False):
    state, runtime = session.state, session.runtime
    previous = state.character
    state.character = character
    if any(
        previous.get(key) != character[key]
        for key in ("map_id", "instance_id", "x", "y", "z")
    ):
        runtime.POSITIONS.rebind_selected(
            state.account_id, state.generation, character["id"]
        )
        state.position = {key: character[key] for key in ("x", "y", "z")}
        state.movement_state = runtime.Movement(state.position)
        for opcode, body in packets:
            if opcode == 13530:
                runtime.WORLD.update(
                    state.generation, character, opcode, body, include_sender=False
                )
        session.mark_static_sync_pending()
    session.publish_settled_quest_packets(packets)
    if refresh_story_rooms:
        from . import owned_story_dispatch

        owned_story_dispatch.refresh_group(session)


def _requirements_complete(durable, requirements):
    return all(
        durable["trials"].get(identity, {}).get("complete") is True
        for identity in requirements
    )


def _spice_packets(db, store, character, selected, durable, chunks):
    """Project the hidden container only for the verified private gallery owner."""
    from wakfu_server import (
        dungeon_criteria,
        dungeon_object_states,
        owned_story_controller,
        owned_story_mechanics,
        world_scene_sync,
        world_static,
    )
    from wakfu_server.dungeon_achievement_authority import queries_from_snapshot

    if (
        not character.get("instance_id")
        or character["map_id"] != selected["map_id"]
        or selected["map_id"] != 1402
        or selected.get("story_quest_id") != 5254
        or not _requirements_complete(durable, ("cross-inner-gallery",))
    ):
        return []
    native = owned_story_mechanics.sources(selected)
    source = next((row for row in native["objects"] if row["id"] == 34818), None)
    program = native["programs"].get("34818")
    if (
        not source
        or source["type"] != "GenericActivableInteractiveElement"
        or not program
        or program["descriptor_id"] != 1531
        or world_static.dynamic_state(1402, 34818)
        != dungeon_object_states.state_payload(visible=False, usable=False)
    ):
        return []
    if chunks is None:
        chunks = world_scene_sync.neighborhood(world_scene_sync.chunk(character))
    if tuple(map(int, source["chunk"].split("_"))) not in chunks:
        return []
    # The checkpoint and its objective may have just settled in this transaction.
    available = False
    if not _requirements_complete(durable, ("collect-spice",)):
        row = db.execute(
            "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
            (character["id"],),
        ).fetchone()
        action = program["groups"][0]["actions"][0]
        available = row is not None and dungeon_criteria.evaluate(
            store,
            action["criterion"],
            character=character,
            queries=queries_from_snapshot(row["snapshot"]),
        )
    effect = owned_story_controller._element_state(
        34818, 1, available, available, False
    )
    return list(owned_story_controller._element_packets(1402, [effect]))


def _passage_packets(
    db, store, character, selected, durable, *, chunks=None, hydrating=False
):
    if selected.get("id") == "wabbit-pyramid-spice-1402":
        return _spice_packets(db, store, character, selected, durable, chunks)
    reviewed = selected.get("travel_projection")
    if reviewed is not None:
        from wakfu_server import (
            generic_transports,
            owned_story_controller,
            world_scene_sync,
        )

        source_id = reviewed["source_id"]
        source = generic_transports.source(selected["map_id"], source_id)
        if source is None:
            raise ValueError("Owned trial passage lost its pinned native teleporter")
        if chunks is not None and world_scene_sync.chunk(source) not in chunks:
            return []
        opened = _requirements_complete(
            durable, selected["travel_requirements"][str(source_id)]
        )
        return list(
            owned_story_controller._element_packets(
                selected["map_id"],
                [
                    dict(object_id=source_id, state=1, visible=True, usable=opened),
                    dict(
                        object_id=reviewed["alias_id"],
                        state=1,
                        visible=False,
                        usable=False,
                        blocks_movement=False,
                    ),
                ],
            )
        )
    gates = selected.get("travel_requirements")
    if not gates and selected["id"] != "huppermage-flooded-1026":
        return []
    from wakfu_server import dungeon_object_states, generic_transports, world_scene_sync

    if chunks is None:
        chunks = world_scene_sync.neighborhood(world_scene_sync.chunk(character))
    if selected["id"] == "huppermage-flooded-1026":
        packets = []
        if hydrating and character["map_id"] == 1026 and character.get("instance_id"):
            from wakfu_server import world_static

            # The course accounts for each cell itself. Native bEa cuts the
            # path before reporting WALKIN/OUT whenever field 2 state is 1.
            # Override the two unused strips only after their scene loads.
            payload = dungeon_object_states.state_payload(
                state_id=0, visible=False, usable=False
            )
            for identity in (26179, 26180):
                row = world_static._MAPS[1026].get(identity)
                if (
                    row is not None
                    and row["type"] == "StoppingPositionZoneTrigger"
                    and tuple(map(int, row["chunk"].split("_"))) in chunks
                ):
                    packets.append(
                        (12344, struct.pack(">qH", identity, len(payload)) + payload)
                    )
        if (0, -3) not in chunks:
            return packets
        trial = next(
            row for row in selected["trials"] if row["kind"] == "resource_course"
        )
        progress = durable["trials"].get(trial["id"], {}).get("program") or {}
        chest = dict(
            kind="element_state",
            object_id=trial["program"]["chest_source_id"],
            state=1,
            visible=True,
            usable=progress.get("stage") == "chest",
            blocks_movement=True,
        )
        packets.extend(executor(selected)(db, store, character, [chest]))
        return packets
    # Roomless trials skip ordinary dungeon door publication. Reveal only
    # hidden native gates from the same durable requirements as handle_travel.
    from wakfu_server import world_static

    map_id = selected["map_id"]
    if character.get("map_id") != map_id or not character.get("instance_id"):
        return []
    hidden = dungeon_object_states.state_payload(visible=False, usable=False)
    packets = []
    for identity, requirements in gates.items():
        source = generic_transports.source(map_id, int(identity))
        if (
            not requirements
            or source is None
            or world_static.dynamic_state(map_id, source["id"]) != hidden
            or world_scene_sync.chunk(source) not in chunks
        ):
            continue
        opened = _requirements_complete(durable, requirements)
        packets.append(
            dungeon_object_states.state_packet(
                source,
                map_id=map_id,
                instance_id=character["instance_id"],
                visible=opened,
                usable=opened,
            )
        )
    return packets


def projection(db, store, character, selected, *, restore=False, result=None):
    """Hydrate persisted native gates/guards after loading or a real action."""
    from wakfu_server import owned_world_light_program
    from . import owned_world_stealth_actor_dispatch

    durable = trials._load_state(db, character, selected)
    effects = []
    for trial in selected["trials"]:
        if trial["kind"] == "light_course":
            current = durable["trials"].get(trial["id"], {})
            if result is not None and selected["id"] == "huppermage-labyrinth-1027":
                # Retain the same authenticated snapshot for post-commit
                # presentation. No second query or client-supplied counter.
                result["light_program"] = current.get("program")
            effects.extend(owned_world_light_program.gate_effects(trial, current))
            if restore:
                now_ms = int(store.now().timestamp() * 1000)
                if result is not None and result.get("light_program"):
                    program = result["light_program"]
                    if (
                        program["stage"] == "active"
                        and program["deadline_ms"] <= now_ms
                    ):
                        result["light_program"] = None
                effects.extend(
                    owned_world_light_program.reconnect_effects(
                        trial, current, now_ms=now_ms
                    )
                )
    packets = list(executor(selected)(db, store, character, effects))
    packets.extend(_passage_packets(db, store, character, selected, durable))
    packets.extend(
        owned_world_stealth_actor_dispatch.render(selected, durable, character)
    )
    return packets


def _publish_light(session, result):
    if "light_program" in result:
        owned_world_light_dispatch.sync(session, result["light_program"])


def handle_interaction(session):
    state, runtime = session.state, session.runtime
    if state.opcode != 12870 or not getattr(
        state.connection, "owned_object_trials_active", False
    ):
        return False
    if not isinstance(state.body, bytes) or len(state.body) != 12:
        return False
    if session.environment_blocked():
        raise ValueError(
            "Owned object trial action is unavailable during an occupation"
        )
    from wakfu_server.environment_interactions import _guard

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
            configuration = _configuration(db, current)
            if configuration is None:
                state.connection.owned_object_trials_active = False
                return False
            selected = trials.policy(configuration)
            source_id = struct.unpack_from(">q", state.body)[0]
            if source_id == selected.get("travel_projection", {}).get("alias_id"):
                raise ValueError("Use the native passage after following the tracks")
            if source_id not in {row["id"] for row in selected["sources"]}:
                return False
            _guard(db, current["id"])
            result = trials.interact(
                db,
                runtime.STORE,
                current,
                state.body,
                token=uuid4().hex,
                generation=state.generation,
                apply_effects=executor(selected),
            )
            character = runtime.STORE.character(state.account_id, current["id"], db)
            if result["changed"]:
                result["packets"].extend(
                    projection(db, runtime.STORE, character, selected, result=result)
                )
        state.connection.owned_object_trial_pending = result.get("pending")
        _publish(session, character, result["packets"])
        _publish_light(session, result)
    return True


def ready(session):
    """Offer the native entry presentation only to an actually loaded owner."""
    state, runtime = session.state, session.runtime
    if (
        not state.loaded
        or state.character is None
        or not getattr(state.connection, "owned_object_trials_active", False)
        or not state.character.get("instance_id")
        or state.character.get("map_id") not in trials.trial_maps()
    ):
        return
    identity = (state.character["id"], state.character["instance_id"])
    if getattr(state.connection, "owned_object_trial_ready", None) == identity:
        return
    from wakfu_server.inventory_items import _lease
    from wakfu_server.environment_interactions import _guard

    packets = []
    result = {}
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
            _lease(runtime.STORE, db, state.account_id, state.generation, current["id"])
            _guard(db, current["id"])
            selected, _ = trials._scope(db, runtime.STORE, current)
            key = f'owned-object-trial:{selected["id"]}:{current["instance_id"]}:ready'
            if (
                db.execute(
                    "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                    (current["id"], key),
                ).fetchone()
                is None
            ):
                from wakfu_server import bilbyza_totem_trial

                if selected["id"] == bilbyza_totem_trial.PROFILE:
                    packets.extend(
                        bilbyza_totem_trial.opened(db, runtime.STORE, current)
                    )
                applied = executor(selected)(
                    db, runtime.STORE, current, selected.get("entry_effects", ())
                )
                packets.extend(applied)
                trials.storage.record_event(
                    db,
                    current["id"],
                    key,
                    dict(
                        schema=trials.SCHEMA,
                        owner=current["id"],
                        instance_id=current["instance_id"],
                        state=trials._load_state(db, current, selected),
                        event=dict(kind="ready"),
                        presentation_due_ms=getattr(applied, "presentation_due_ms", 0),
                    ),
                )
            initial_presentation = bool(packets)
            packets.extend(
                projection(
                    db, runtime.STORE, current, selected, restore=True, result=result
                )
            )
            if not initial_presentation and "light_program" in result:
                program = result["light_program"] or {}
                if program.get("stage") in (None, "failed"):
                    from wakfu_server.ecology_feedback import information
                    from wakfu_server.owned_world_light_program import START_HINT

                    packets.append(information(START_HINT))
    state.connection.owned_object_trial_ready = identity
    if packets:
        session.publish_settled_quest_packets(packets)
    _publish_light(session, result)


def poll(session):
    state, runtime = session.state, session.runtime
    if (
        not getattr(state.connection, "owned_object_trials_active", False)
        or not state.loaded
        or state.character is None
        or state.fight is not None
        or state.combat_session is not None
        or state.spectator_session is not None
    ):
        return
    if (
        not state.character.get("instance_id")
        or state.character.get("map_id") not in trials.trial_maps()
    ):
        state.connection.owned_object_trials_active = False
        state.connection.owned_object_trial_pending = None
        state.connection.owned_object_trial_ready = None
        return
    ready(session)
    # Only an active timed declaration polls its persisted deadline. Other
    # owned trials keep their unchanged pending-occupation scheduling.
    if getattr(state.connection, "owned_object_trial_timer", None) is None:
        with runtime.STORE.connection() as db:
            configuration = _configuration(db, state.character)
            selected = (
                trials.policy(configuration) if configuration is not None else None
            )
            state.connection.owned_object_trial_timer = bool(
                selected is not None
                and any(row["kind"] == "light_course" for row in selected["trials"])
            )
    now_ms = int(runtime.STORE.now().timestamp() * 1000)
    if state.connection.owned_object_trial_timer and now_ms >= getattr(
        state.connection, "owned_object_trial_poll_ms", 0
    ):
        state.connection.owned_object_trial_poll_ms = now_ms + 1000
        from wakfu_server.inventory_items import _lease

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
                _lease(
                    runtime.STORE, db, state.account_id, state.generation, current["id"]
                )
                selected, _ = trials._scope(db, runtime.STORE, current)
                result = trials.due_tick(
                    db,
                    runtime.STORE,
                    current,
                    token=uuid4().hex,
                    apply_effects=executor(selected),
                )
                character = runtime.STORE.character(state.account_id, current["id"], db)
            if result["changed"]:
                _publish(session, character, result["packets"])
                # due_tick only changes the course on a committed expiry.
                owned_world_light_dispatch.sync(session)
    pending = getattr(state.connection, "owned_object_trial_pending", None)
    if pending is None or runtime.STORE.now().timestamp() * 1000 < pending["due_ms"]:
        return
    if state.fight is not None or state.combat_session is not None:
        return
    from wakfu_server.environment_interactions import _guard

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
            if current["instance_id"] != pending["instance_id"]:
                state.connection.owned_object_trial_pending = None
                return
            selected, _ = trials._scope(db, runtime.STORE, current)
            _guard(db, current["id"])
            result = trials.complete_interaction(
                db,
                runtime.STORE,
                current,
                pending["token"],
                generation=state.generation,
                apply_effects=executor(selected),
            )
            character = runtime.STORE.character(state.account_id, current["id"], db)
            result["packets"].extend(
                projection(db, runtime.STORE, character, selected, result=result)
            )
        state.connection.owned_object_trial_pending = None
        _publish(
            session,
            character,
            result["packets"],
            refresh_story_rooms=result.get("refresh_story_rooms", False),
        )
        _publish_light(session, result)


def settled_walk_prefix(state, movement):
    """Count previously settled steps when a trigger splits or extends a walk."""
    previous = getattr(state.connection, "settled_trial_walk", None)
    if not previous or not getattr(
        state.connection, "owned_object_trials_active", False
    ):
        return 0
    route, path = previous
    if route is not state.movement_state or state.position != path[-1]:
        return 0
    start = movement["start_position"]
    steps = movement["steps"]
    if start == state.position or not steps:
        return 0
    for index, point in enumerate(path[:-1]):
        if point != start:
            continue
        count = min(len(steps), len(path) - index - 1)
        if count == len(steps) and path[index + count] != movement["end_position"]:
            continue
        if all(
            path[i + 1][axis] - path[i][axis] == step["d" + axis]
            for i, step in enumerate(steps[:count], index)
            for axis in ("x", "y", "z")
        ):
            return count
    return 0


def validate_redirect(state, movement, configuration):
    """Only the suffix following the committed trial cell can advance a course."""
    count = settled_walk_prefix(state, movement)
    if not count and configuration is not None:
        selected = configuration["topology"].get("owned_object_trials")
        if selected and any(
            row["kind"] in _CONTIGUOUS_COURSES for row in selected["trials"]
        ):
            raise ValueError("Resume the course from the last settled cell")
    return count


def _landing_executor(selected):
    apply = executor(selected)
    if selected["id"] != "huppermage-infiltration-1028" or selected["map_id"] != 1028:
        return apply

    # In the installed 2082 script, 16562 only opens the combat rules panel.
    # Neither 16563 nor 16586 closes it. This world course has no combat
    # teardown and already supplies its own instructions on entry.
    overlay = dict(kind="scenario_event", scenario=2082, event=16562)

    def apply_world_effects(db, store, character, effects):
        return apply(db, store, character, [row for row in effects if row != overlay])

    return apply_world_effects


def arm_movement(session, path):
    """Observe the whole accepted path durably, including redirect/loop moves.

    Logical positions already committed by the normal movement owner are
    flushed before this observer; it never validates or invents a movement.
    """
    state, runtime = session.state, session.runtime
    if not getattr(state.connection, "owned_object_trials_active", False):
        return
    from wakfu_server.inventory_items import _lease
    from wakfu_server.environment_interactions import _guard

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
            configuration = _configuration(db, current)
            if configuration is None:
                state.connection.owned_object_trials_active = False
                return
            _lease(runtime.STORE, db, state.account_id, state.generation, current["id"])
            _guard(db, current["id"])
            selected = trials.policy(configuration)
            result = trials.on_landing(
                db,
                runtime.STORE,
                current,
                [[point[key] for key in ("x", "y", "z")] for point in path],
                token=uuid4().hex,
                apply_effects=_landing_executor(selected),
            )
            character = runtime.STORE.character(state.account_id, current["id"], db)
            if result["changed"]:
                result["packets"].extend(
                    projection(db, runtime.STORE, character, selected, result=result)
                )
        if result.get("cancelled_occupation"):
            state.connection.owned_object_trial_pending = None
        state.connection.settled_trial_walk = (
            (state.movement_state, path)
            if any(row["kind"] in _TRACKED_WALKS for row in selected["trials"])
            else None
        )
        _publish(
            session,
            character,
            result["packets"],
            refresh_story_rooms=result.get("refresh_story_rooms", False),
        )
        _publish_light(session, result)


def handle_travel(session, configuration, *, source_allowed, in_fight):
    if trials.policy(configuration) is None:
        return False
    state, runtime = session.state, session.runtime
    from wakfu_server import owned_quest_transfers

    source_id = struct.unpack_from(">q", state.body)[0]
    selected = trials.policy(configuration)
    requirements = selected.get("travel_requirements", {}).get(str(source_id), ())
    if requirements:
        with runtime.STORE.connection() as db:
            selected, current = trials._scope(
                db, runtime.STORE, state.character, lock=False
            )
            durable = trials._load_state(db, current, selected)
            if not _requirements_complete(durable, requirements):
                raise ValueError(
                    "Complete the physical challenge before using its far exit"
                )

    declaration = owned_quest_transfers.selection(configuration["topology"], state.body)
    if declaration is not None:
        from wakfu_server import (
            generic_transports,
            dungeon_runtime,
            dungeon_entry_access,
        )
        from wakfu_server.combat_terrain import map_geometry

        source_id, destination_id, _, _ = struct.unpack(">qiBi", state.body)
        source = generic_transports.source(state.character["map_id"], source_id)
        destination = next(
            row
            for row in source["destinations"]
            if row["destination_id"] == destination_id
        )
        entry = owned_quest_transfers.transfer(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character["id"],
            state.body,
            source_allowed=source_allowed,
            in_fight=in_fight,
            criterion_allowed=lambda actor, criterion: dungeon_entry_access.evaluate(
                runtime.STORE,
                criterion,
                character=actor,
                destination_map_id=destination["map_id"],
            ),
            initialize_instance=lambda db, admitted: dungeon_runtime.initialize_instance(
                db,
                admitted,
                groups=runtime.COMBAT_GROUPS,
                geometry=map_geometry(destination["map_id"]),
                store=runtime.STORE,
            ),
            resolve_destination=dungeon_runtime.entry_destination,
            positions=runtime.POSITIONS,
        )
        session.queue_dungeon_entry_missions(entry)
        state.connection.owned_object_trials_active = False
        state.connection.owned_object_trial_pending = None
        session.deliver_dungeon_transitions(before_action=True)
        return True
    from wakfu_server import owned_story_exits, dungeon_exit, player_parties

    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        with runtime.STORE.connection() as db:
            player_parties._lock_members(db, [state.character["id"]])
            runtime.STORE.lock_transition_owner(
                db, state.account_id, state.generation, state.character["id"]
            )
            current = runtime.STORE.character(
                state.account_id, state.character["id"], db
            )
            authenticated = owned_story_exits.authenticate_exit(
                db, runtime.STORE, current, state.body, source_allowed=source_allowed
            )
            selected, _ = trials._scope(db, runtime.STORE, current)
            trials.cancel_pending(db, current, selected)
            destination = {
                key: authenticated["destination"][key]
                for key in ("map_id", "x", "y", "z")
            }
            dungeon_exit._leave(
                runtime.STORE,
                state.account_id,
                state.generation,
                current["id"],
                in_fight=in_fight,
                destination_for=lambda *_: destination,
                _db=db,
            )
        runtime.POSITIONS.rebind_selected(
            state.account_id, state.generation, current["id"]
        )
    state.connection.owned_object_trial_pending = None
    state.connection.owned_object_trials_active = False
    session.deliver_dungeon_transitions(before_action=True)
    return True
