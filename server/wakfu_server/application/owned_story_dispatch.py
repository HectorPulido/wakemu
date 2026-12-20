"""Session adapters for declared private room stories and their native effects.

Unrelated scenes have no marker and retain their existing dispatch. Every
mutation uses the normal account position fence, lease, idle guard and shared
quest publication; no client-facing progress command is added.
"""

import struct
import time
from uuid import uuid4

from wakfu_server import owned_story_controller as controller
from wakfu_server import owned_story_mechanics as mechanics

# The client reports both edges of a zone separately from committed movement.
_ZONE_BOUNDARY_ACTIONS = (9, 10)

# Combat cinematics hide the HUD and schedule their cleanup in the loaded
# map's Lua context. Combat return 13974 discards that context. Match exact
# scene packets only, leaving the preceding victory notifications in place.
_RETURN_SCENES = {
    (987, struct.pack(">BiiBq", 0, 16024, 2019, 1, 0)): "zinit-cult-cave-987",
    (1002, struct.pack(">BiiB", 0, 16159, 2045, 0)): "bovis-lair-1002",
    (1002, struct.pack(">BiiB", 0, 16161, 2045, 0)): "bovis-lair-1002",
    (1158, struct.pack(">BiiB", 0, 19837, 2341, 0)): "amakna-riktus-1158",
    (1303, struct.pack(">BiiB", 0, 21267, 2453, 0)): "eliocalypse-aguabrial-peak-1303",
}
# Public quest victories have no private controller or follow-up objective.
# Only a committed result can supply the original scene to this socket.
_PUBLIC_RETURN_SCENES = {
    (1351, struct.pack(">BiiB", 0, 21654, 2489, 0)): "despair-4952-meeting",
}
_RETURN_CALLBACK_GRACE_SECONDS = 3.0


def defer_return_scene(state, body):
    """Hold a combat result scene until the returning map is loaded."""
    character = state.character
    if character.get("instance_id") == 0:
        story = _PUBLIC_RETURN_SCENES.get((character["map_id"], body))
    elif character.get("instance_id"):
        story = _RETURN_SCENES.get((character["map_id"], body))
    else:
        return False
    if (
        character["instance_id"]
        and character["map_id"] == 1295
        and body.startswith(struct.pack(">BiiB", 0, 21277, 2454, 1))
    ):
        # Horizon's authored defeat scene references this visit's Pandora.
        from wakfu_server import owned_story_npcs

        try:
            pandora = owned_story_npcs.actor_id(character["instance_id"], 900)
        except ValueError:
            return False
        if body == struct.pack(">BiiBq", 0, 21277, 2454, 1, pandora):
            story = "eliocalypse-4827-horizon"
    if story is None:
        return False
    state.connection.owned_story_return_scene = (
        state.generation,
        character["id"],
        character["instance_id"],
        story,
        body,
    )
    return True


def _waiting_for_return_scene(state, now):
    """Protect the loaded scene's callback window from the older victory clock."""
    connection = state.connection
    held = getattr(connection, "owned_story_return_scene", None)
    timer = getattr(connection, "owned_story_return_timer", None)
    if not held and not timer:
        return False
    owner = (
        state.generation,
        state.character["id"],
        state.character.get("instance_id"),
    )
    if held and held[:3] == owner and getattr(state, "world_snapshot_pending", False):
        return True
    if timer is None:
        return False
    marker = getattr(connection, "pending_owned_story_scene", None)
    if timer[:3] == owner and timer[3] == marker and now < timer[4]:
        return True
    connection.owned_story_return_timer = None
    return False


def _configuration(db, character):
    if not controller.recognizes_instance(db, character.get("instance_id")):
        return None
    from wakfu_server import dungeon_runtime

    return dungeon_runtime.configuration_for_instance(db, character["instance_id"])[1]


def _result(db, store, character, outcome):
    # Native transfers and skipped-scene continuations may move inside this tx.
    character = store.character(character["account_id"], character["id"], db)
    selected, completed = controller._scope(db, store, character)
    pending = controller.pending_scene(db, store, character, selected, completed)
    return dict(
        outcome,
        character=character,
        handled=True,
        completed=[],
        pending_scene=pending,
    )


def _zone_boundary(selected, map_id, object_id, action, parameter, *, trials=None):
    """Only committed movement can produce zone effects and receipts."""
    if parameter != 0 or not selected or selected.get("map_id") != map_id:
        return False
    walkon = action == 5
    if not walkon and action not in _ZONE_BOUNDARY_ACTIONS:
        return False
    native = mechanics.sources(selected)
    if (
        str(object_id) in native["programs"]
        or any(
            step["kind"] == "interactive" and step["reference"] == object_id
            for step in selected["steps"]
        )
        or any(
            transfer["source_id"] == object_id
            for transfer in selected.get("native_transfers", ())
        )
    ):
        return False
    for row in native["objects"]:
        if row["id"] != object_id:
            continue
        if row["map_id"] != map_id:
            return False
        if not walkon:
            return controller.is_zone_source(selected, row)
        if trials and any(source["id"] == object_id for source in trials["sources"]):
            return False
        # The client reports WALKON even for passive strips in the story
        # archive. A report cannot activate the strip or grant progress.
        if row["type"] == "PositionTrigger":
            return True
        # The Occullege hub and four arenas stop walks at these strips.
        # Their WALKON reports have no action. Only the separate portals
        # and room victories advance the elemental trials.
        if (
            row["type"] == "StoppingPositionTrigger"
            and selected.get("id") == "huppermage-occullege-1029"
            and trials is None
            and object_id in (26203, 26204, 26206, 26207, 26208)
        ):
            return not any(
                link["source_id"] == object_id
                for link in selected.get("native_links", ())
            )
        # Stopping strips belong to the movement trial that owns the checkpoint.
        return (
            row["type"] == "StoppingPositionTrigger"
            and bool(trials)
            and trials["map_id"] == map_id
            and trials.get("native_sources") == selected.get("native_sources")
            and any(
                trial["kind"] == "zone_checkpoint"
                and object_id in trial["destination_zone_ids"]
                for trial in trials["trials"]
            )
        )
    if walkon:
        return False
    # The client also reports ambient zones absent from the story's pins.
    # Require a real ZoneTrigger on this map, never an arbitrary unknown ID.
    from wakfu_server import world_static

    row = world_static._MAPS.get(map_id, {}).get(object_id)
    return row is not None and row["type"] == "ZoneTrigger"


def interact(store, account_id, generation, location, body, *, loaded, blocked):
    if blocked or not loaded or not isinstance(body, bytes) or len(body) != 12:
        raise ValueError("Owned story interaction is unavailable")
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.simple_item_actions import _idle

    object_id, action, parameter = struct.unpack(">qHH", body)
    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        _guard(db, location["id"])
        character = store.character(account_id, location["id"], db)
        _idle(db, character["id"], store.now())
        selected, completed = controller._scope(db, store, character)
        if _zone_boundary(selected, character["map_id"], object_id, action, parameter):
            return None
        if (
            controller.pending_scene(db, store, character, selected, completed)
            is not None
        ):
            raise ValueError("The owned story cinematic is still pending")
        if selected["id"] == "astrub-temple-887" and object_id in (
            23399,
            23400,
            23405,
            23456,
            23422,
            23401,
            23406,
        ):
            raise ValueError(
                "The passage opens automatically after the group is defeated"
            )
        from wakfu_server import owned_story_dynamic_pickups

        pickup = owned_story_dynamic_pickups.interact(db, store, character, body)
        if pickup is not None:
            return _result(db, store, character, pickup)
        transfers = [
            row
            for row in selected.get("native_transfers", ())
            if row["source_id"] == object_id
        ]
        if transfers:
            transfer = transfers[0]
            wire_action = transfer.get("wire_action", 0)
            if (
                action != wire_action
                or parameter
                or not set(transfer["requires"]) <= completed
            ):
                raise ValueError("Owned artifact travel is not unlocked")
            sources = mechanics.sources(selected)
            native = next(
                (row for row in sources["objects"] if row["id"] == object_id),
                None,
            )
            position = tuple(character[axis] for axis in "xyz")
            if "wire_action" in transfer:
                from wakfu_server.owned_story_generic_entry import validate_approaches

                nearby = native is not None and position in validate_approaches(
                    native, sources["interaction_approaches"][str(object_id)]
                )
            else:
                nearby = (
                    native is not None
                    and abs(character["z"] - native["z"]) <= 1
                    and abs(character["x"] - native["x"])
                    + abs(character["y"] - native["y"])
                    <= 1
                )
            if not nearby:
                raise ValueError("Owned artifact travel is outside its native approach")
            packets = mechanics.native_transfer(
                db,
                store,
                character,
                selected,
                object_id,
                transfer["effect_reference"],
                wire_action=wire_action,
            )
            if "wire_action" in transfer:
                outcome = controller._settle(
                    db,
                    store,
                    character,
                    selected,
                    completed,
                    kind="interactive",
                    reference=object_id,
                    evidence=dict(
                        object_id=object_id,
                        action=action,
                        parameter=parameter,
                        source_position=list(position),
                        destination=[character[axis] for axis in "xyz"],
                    ),
                    apply_effects=mechanics.executor(selected),
                )
                packets.extend(outcome["packets"])
            return _result(
                db, store, character, dict(applied=True, packets=packets, step=None)
            )
        from wakfu_server import owned_companion_rescue

        rescue_packets = []
        rescue = owned_companion_rescue.policy(selected)
        if rescue is not None and object_id == rescue["source_id"]:
            # Existing owners may first encounter the optional rescue on a later visit.
            rescue_packets.extend(
                owned_companion_rescue.admit(db, store, character, selected)
            )
        visuals = mechanics.object_visuals(
            db, store, character, selected, object_id, action
        )
        rescue_packets.extend(
            owned_companion_rescue.interact(
                db, store, character, selected, object_id, action
            )
        )
        outcome = controller.interact(
            db, store, character, body, apply_effects=mechanics.executor(selected)
        )
        if not outcome["applied"] and object_id in selected.get(
            "recoverable_native_loot", ()
        ):
            # A once-earned discovery stays earned; its native empty-inventory
            # pickup can still recover an item destroyed or consumed later.
            recoverable = [
                effect
                for step in selected["steps"]
                if step["id"] in completed
                and step["kind"] == "interactive"
                and step["reference"] == object_id
                for effect in step["effects"]
                if effect["kind"] == "native_loot"
                and effect.get("source_id") == object_id
            ]
            if recoverable:
                outcome["packets"].extend(
                    mechanics.executor(selected)(db, store, character, recoverable)
                )
        if (
            not outcome["applied"]
            and not visuals
            and not outcome["packets"]
            and not any(
                step["kind"] == "interactive"
                and step["reference"] == object_id
                and step["id"] in completed
                for step in controller.effective_steps(selected)
            )
        ):
            raise ValueError("Complete the current room before using this object")
        outcome["packets"] = visuals + rescue_packets + outcome["packets"]
        return _result(db, store, character, outcome)


def callback(store, account_id, generation, location, body, *, pending_step, blocked):
    if blocked:
        raise ValueError("Owned story scene is unavailable during combat")
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.environment_interactions import _guard

    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        _guard(db, location["id"])
        current = store.character(account_id, location["id"], db)
        selected, _ = controller._scope(db, store, current)
        outcome = controller.on_scene_complete(
            db,
            store,
            current,
            body,
            pending_step=pending_step,
            apply_effects=mechanics.executor(selected),
        )
        return _result(db, store, current, outcome)


def publish(session, result, *, npc_reference=None):
    state, runtime = session.state, session.runtime
    previous = state.character
    state.character = result["character"]
    moved = any(
        previous.get(key) != state.character.get(key)
        for key in ("map_id", "instance_id", "x", "y", "z")
    )
    if moved:
        state.position = {key: state.character[key] for key in ("x", "y", "z")}
        state.movement_state = runtime.Movement(state.position)
        runtime.POSITIONS.rebind_selected(
            state.account_id, state.generation, state.character["id"]
        )
        for packet in result["packets"]:
            if packet[0] in (13530, 13259):
                runtime.WORLD.update(
                    state.generation, state.character, *packet, include_sender=False
                )
        session.mark_static_sync_pending()
    pending = result.get("pending_scene")
    if any(packet[0] == 13411 for packet in result["packets"]):
        state.connection.pending_owned_story_scene = (
            None if pending is None else pending["marker"]
        )
    elif pending is None:
        state.connection.pending_owned_story_scene = None
    state.connection.owned_story_poll_due = 0
    session.publish_settled_quest_packets(result["packets"])
    refresh_group(session, npc_reference=npc_reference, settled_step=result.get("step"))


def _handle_interaction(session, *, interrupted_attack=None):
    state, runtime = session.state, session.runtime
    if state.opcode != 12870 or not state.character.get("instance_id"):
        return False
    with runtime.STORE.connection() as db:
        configuration = _configuration(db, state.character)
        if configuration is None:
            return False
        if (
            len(state.body) == 12
            and state.character["map_id"] == 554
            and struct.unpack_from(">q", state.body)[0] == 27669
            and configuration["topology"].get("owned_story_controller", {}).get("id")
            == "bilbyza-stage-554"
        ):
            return False  # Preserve the original stage-bound reward transaction.
        if (
            state.character["map_id"] == 524
            and state.body == struct.pack(">qHH", 18088, 0, 0)
            and configuration["topology"].get("owned_story_controller", {}).get("id")
            == "frigost-nileza-vault"
        ):
            return False  # The native generic reward settles the three-key payment.
        from wakfu_server import owned_story_generic_transfer
        from wakfu_server import owned_story_generic_return
        from wakfu_server import quest_chest_supplies

        if quest_chest_supplies.owns_story_action(
            db, configuration, state.character["map_id"], state.body
        ):
            return False  # The chest occupation owns validation and settlement.
        if owned_story_generic_return.selection(configuration, state.body) is not None:
            return False  # The shared timed entry adapter owns the public return.
        if (
            owned_story_generic_transfer.selection(configuration, state.body)
            is not None
        ):
            return False  # The shared entry adapter owns the atomic private handoff.
        if len(state.body) == 12 and struct.unpack_from(">q", state.body)[0] in {
            row["source_id"]
            for row in configuration["topology"].get("native_story_exits", ())
        }:
            return False
        # Boundary notifications must not cancel a timed interaction or
        # flush an in-flight walk just to discard the report.
        if len(state.body) == 12 and _zone_boundary(
            configuration["topology"].get("owned_story_controller"),
            state.character["map_id"],
            *struct.unpack(">qHH", state.body),
            trials=configuration["topology"].get("owned_object_trials"),
        ):
            # Walking to an enemy can produce repeated passive zone reports.
            # Keep the original deadline and let resume_actor_approach recheck
            # the lease, scene, destination and combat state before dispatch.
            if interrupted_attack is not None and state.pending_actor_approach is None:
                state.pending_actor_approach = interrupted_attack
            return True
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        from wakfu_server import owned_story_object_operations

        if owned_story_object_operations.begin(session):
            return True
        result = interact(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            state.body,
            loaded=state.loaded,
            blocked=session.environment_blocked()
            or state.environment_ticket is not None,
        )
        if result is not None:
            publish(session, result)
    return True


def handle_callback(session):
    state, runtime = session.state, session.runtime
    marker = getattr(state.connection, "pending_owned_story_scene", None)
    if marker is None:
        return False
    if marker[0] != state.character.get("instance_id"):
        state.connection.pending_owned_story_scene = None
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(account_id=state.account_id)
        result = callback(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            state.body,
            pending_step=marker,
            blocked=state.fight is not None or state.combat_session is not None,
        )
        publish(session, result)
    return True


def _visible_ids(selected, character, chunks=None):
    from wakfu_server.world_scene_sync import chunk, neighborhood

    if chunks is None:
        chunks = neighborhood(chunk(character))
    return {
        row["id"]
        for row in (
            *mechanics.sources(selected)["objects"],
            *controller.supplemental_sources(selected),
        )
        if tuple(map(int, row["chunk"].split("_"))) in chunks
    }


def hydrate(session, *, chunks=None, room_handoff=False):
    """Restore native objects and deliver any held return scene exactly once."""
    from . import owned_object_trial_dispatch

    owned_object_trial_dispatch.hydrate(session, chunks=chunks)
    state, runtime = session.state, session.runtime
    returning = None
    delivered = None
    if chunks is None and not room_handoff:
        returning = getattr(state.connection, "owned_story_return_scene", None)
    if returning is not None and returning[2] == 0:
        # Lua 2489 restores the HUD itself after 21.5 s. A preceding 13974 is
        # essential: unloading the map after 21654 destroys that timer.
        character = state.character
        body = returning[4]
        owner = (state.generation, character["id"], character.get("instance_id"))
        if (
            returning[:3] == owner
            and _PUBLIC_RETURN_SCENES.get((character["map_id"], body)) == returning[3]
            and state.world_snapshot_pending
        ):
            runtime.send_batch(state.connection, state.service, ((13411, body),))
        state.connection.owned_story_return_scene = None
        returning = None
    if stage_ready(session):
        state.connection.owned_story_active = False
        return True
    if not state.character.get("instance_id"):
        state.connection.owned_story_active = False
        state.connection.owned_presentation_context = None
        return False
    with runtime.STORE.connection() as db:
        configuration = _configuration(db, state.character)
        if configuration is None:
            state.connection.owned_story_active = False
            state.connection.owned_presentation_context = None
            return False
        selected, completed = controller._scope(
            db, runtime.STORE, state.character, check_position=False, lock=False
        )
        if mechanics.sources(selected).get("presentation_groups"):
            from wakfu_server.achievements import tutorial_presentation_once

            context = getattr(state.connection, "owned_presentation_context", None)
            if context is None or context[0] != state.character["instance_id"]:
                context = (state.character["instance_id"], uuid4().hex)
                state.connection.owned_presentation_context = context
            tutorial_presentation_once.register_context(db, state.character, context[1])
        visible = _visible_ids(selected, state.character, chunks)
        packets = [
            packet
            for packet in controller.element_packets(selected, completed)
            if struct.unpack_from(">q", packet[1])[0] in visible
        ]
        # The new 13974 discards the old actor registry. Publish referenced
        # scene actors before Lua can use their IDs in the held callback.
        actor_snapshot = None
        if mechanics.sources(selected).get("scene_actors"):
            from wakfu_server.owned_story_admission import hydrate_scene_actors

            actors, actor_snapshot = hydrate_scene_actors(
                state, selected, completed, chunks
            )
            packets.extend(actors)
        if returning is not None and returning[:4] == (
            state.generation,
            state.character["id"],
            state.character["instance_id"],
            selected["id"],
        ):
            body = returning[4]
            scene = controller.pending_scene(
                db, runtime.STORE, state.character, selected, completed
            )
            if (
                scene is not None
                and scene["event"] == struct.unpack_from(">i", body, 1)[0]
            ):
                packets.append((13411, body))
                duration = mechanics.sources(selected)["scenes"][str(scene["event"])][
                    "duration_ms"
                ]
                delivered = scene["marker"], duration
        if mechanics.sources(selected).get("reviewed_dynamic_pickups"):
            from wakfu_server import owned_story_dynamic_pickups

            packets.extend(
                owned_story_dynamic_pickups.packets(db, runtime.STORE, state.character)
            )
        from wakfu_server import owned_story_traps

        traps = owned_story_traps.projection(
            db,
            runtime.STORE,
            runtime.STORE.character(state.account_id, state.character["id"], db),
            configuration,
            initialize=False,
        )
        if traps["active"]:
            projection = dict(
                selected,
                initial_elements=[],
                steps=[dict(id="trap", effects=traps["state_effects"])],
            )
            packets.extend(
                packet
                for packet in controller.element_packets(projection, {"trap"})
                if struct.unpack_from(">q", packet[1])[0] in visible
            )
    instance = state.character["instance_id"]
    if (
        chunks is None
        and selected["id"] == "astrub-temple-887"
        and getattr(state.connection, "temple_hint_instance", None) != instance
    ):
        latest = next(
            (
                step["id"]
                for step in reversed(selected["steps"])
                if step["id"] in completed
            ),
            None,
        )
        hint = controller.progression_hint(selected, latest)
        if hint is not None:
            packets.append(hint)
        state.connection.temple_hint_instance = instance
    runtime.send_batch(state.connection, state.service, packets)
    if returning is not None:
        state.connection.owned_story_return_scene = None
    if delivered is not None:
        # The player can leave the results open longer than the entire movie.
        # Only a successful full scene write starts the local fallback clock.
        marker, duration = delivered
        state.connection.pending_owned_story_scene = marker
        state.connection.owned_story_return_timer = (
            *returning[:3],
            marker,
            time.monotonic() + duration / 1000 + _RETURN_CALLBACK_GRACE_SECONDS,
        )
    if actor_snapshot is not None:
        state.connection.owned_scene_actors = actor_snapshot
    state.connection.owned_story_terminal_returns = (
        selected.get("terminal_returns") is not None
    )
    state.connection.owned_story_active = True
    state.connection.owned_story_poll_due = 0
    return True


def arm_movement(session, path):
    """Delay owned zone/hazard observation until the accepted walk completes."""
    from . import owned_object_trial_dispatch

    owned_object_trial_dispatch.arm_movement(session, path)
    state = session.state
    if not getattr(state.connection, "owned_story_active", False):
        return
    state.connection.owned_story_arrival = dict(
        character_id=state.character["id"],
        instance_id=state.character["instance_id"],
        position=tuple(path[-1][key] for key in ("x", "y", "z")),
        path=tuple((cell["x"], cell["y"], cell["z"]) for cell in path),
        token="owned-path:" + uuid4().hex,
        due=time.monotonic() + max(0, len(path) - 1) * 0.5 + 0.1,
    )
    state.connection.owned_story_poll_due = 0


def poll(session):
    """Advance literal scene/fall deadlines and periodic native trap phases."""
    from wakfu_server import owned_story_actor_healing
    from wakfu_server import owned_story_object_operations
    from . import owned_object_trial_dispatch

    owned_story_actor_healing.poll(session)
    owned_story_object_operations.poll(session)
    owned_object_trial_dispatch.poll(session)
    state, runtime = session.state, session.runtime
    if stage_poll(session):
        return
    if (
        not getattr(state.connection, "owned_story_active", False)
        or not state.loaded
        or state.character is None
        or state.fight is not None
        or state.combat_session is not None
        or state.spectator_session is not None
    ):
        return
    now = time.monotonic()
    if now < getattr(state.connection, "owned_story_poll_due", 0):
        return
    if _waiting_for_return_scene(state, now):
        return
    if getattr(state.connection, "owned_story_terminal_returns", False):
        from wakfu_server import owned_story_terminal_returns

        if owned_story_terminal_returns.poll(session):
            return
    arrival = getattr(state.connection, "owned_story_arrival", None)
    if arrival is not None and now < arrival["due"]:
        state.connection.owned_story_poll_due = arrival["due"]
        return
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.environment_interactions import _guard
    from wakfu_server import owned_story_traps

    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        with runtime.STORE.connection() as db:
            _leased_owner(
                runtime.STORE, db, state.account_id, state.generation, state.character
            )
            _guard(db, state.character["id"])
            current = runtime.STORE.character(
                state.account_id, state.character["id"], db
            )
            configuration = _configuration(db, current)
            if configuration is None:
                state.connection.owned_story_active = False
                state.connection.pending_owned_story_scene = None
                state.connection.owned_story_arrival = None
                return
            selected, completed = controller._scope(db, runtime.STORE, current)
            packets = mechanics.complete_reset(db, runtime.STORE, current, selected)
            if any(opcode == 13530 for opcode, _ in packets):
                current = runtime.STORE.character(state.account_id, current["id"], db)
            ready = controller.on_world_ready(db, runtime.STORE, current)
            packets.extend(ready["packets"])
            if any(opcode == 13530 for opcode, _ in ready["packets"]):
                current = runtime.STORE.character(state.account_id, current["id"], db)
            from wakfu_server import owned_story_resource_slots

            packets.extend(
                owned_story_resource_slots.ensure(
                    db, runtime.STORE, current, selected, configuration
                )
            )
            outcome = controller.complete_due_scene(db, runtime.STORE, current)
            packets.extend(outcome["packets"])
            if outcome["applied"]:
                current = runtime.STORE.character(state.account_id, current["id"], db)
            selected, completed = controller._scope(db, runtime.STORE, current)
            from wakfu_server import owned_companion_rescue

            packets.extend(
                owned_companion_rescue.on_temple_cage_approach(
                    db, runtime.STORE, current, selected, completed
                )
            )
            if arrival is not None:
                state.connection.owned_story_arrival = None
                if (
                    arrival["character_id"] == current["id"]
                    and arrival["instance_id"] == current["instance_id"]
                    and arrival["position"]
                    == tuple(current[k] for k in ("x", "y", "z"))
                ):
                    object_id = controller.movement_zone(
                        selected,
                        completed,
                        mechanics.sources(selected)["objects"],
                        arrival["path"],
                    )
                    if object_id is not None:
                        observed = controller.on_zone_trigger(
                            db,
                            runtime.STORE,
                            current,
                            object_id,
                            apply_effects=mechanics.executor(selected),
                            accepted_path=arrival["path"],
                        )
                    else:
                        observed = controller.on_passage_arrival(
                            db,
                            runtime.STORE,
                            current,
                            selected,
                            completed,
                            arrival["path"],
                        )
                    if observed is not None:
                        packets.extend(observed["packets"])
                        if observed["applied"]:
                            current = runtime.STORE.character(
                                state.account_id, current["id"], db
                            )
                            selected, completed = controller._scope(
                                db, runtime.STORE, current
                            )
            pending = controller.pending_scene(
                db, runtime.STORE, current, selected, completed
            )
            trap_projection = owned_story_traps.projection(
                db, runtime.STORE, current, configuration
            )
            if pending is None and mechanics.pending_reset(db, current) is None:

                def fall_effects(inner_db, inner_store, actor, projection):
                    return [
                        mechanics.scenario_packet(
                            selected, projection["reset"]["native_event"]
                        )
                    ]

                fall = owned_story_traps.on_tick(
                    db,
                    runtime.STORE,
                    current,
                    configuration,
                    apply_effects=fall_effects,
                )
                packets.extend(fall["packets"])
            if trap_projection["active"]:
                phase = trap_projection["phase"]
                if getattr(state.connection, "owned_story_trap_phase", None) != phase:
                    projection = dict(
                        selected,
                        initial_elements=[],
                        steps=[
                            dict(id="trap", effects=trap_projection["state_effects"])
                        ],
                    )
                    visible = _visible_ids(selected, current)
                    packets.extend(
                        packet
                        for packet in controller.element_packets(projection, {"trap"})
                        if struct.unpack_from(">q", packet[1])[0] in visible
                    )
                    state.connection.owned_story_trap_phase = phase
            result = _result(
                db,
                runtime.STORE,
                current,
                dict(applied=bool(packets), packets=packets, step=outcome.get("step")),
            )
            now_ms = int(runtime.STORE.now().timestamp() * 1000)
            deadlines = [now_ms + 1000]
            if result["pending_scene"] is not None:
                deadlines.append(result["pending_scene"]["due_ms"])
            falling = mechanics.pending_reset(db, current)
            if falling is not None:
                deadlines.append(falling["payload"]["reset"]["due_ms"])
            if trap_projection["active"]:
                deadlines.append(trap_projection["next_transition_ms"])
        if packets or ready["applied"] or outcome["applied"]:
            publish(session, result)
        else:
            # A real story step can unlock a formation while combat return
            # owns the socket. Recover that durable frontier once after idle
            # hydration for ordinary rooms as well as automatic ambushes.
            frontier = (current["instance_id"], tuple(sorted(completed)))
            from wakfu_server import owned_story_auto_start

            if owned_story_auto_start.declaration(selected) is not None:
                frontier += (
                    owned_story_auto_start.ready_room_orders(configuration, current),
                    owned_story_auto_start.retry_position(state.connection, current),
                    owned_story_auto_start.deck_retry_position(
                        state.connection, current
                    ),
                )
            if getattr(state.connection, "owned_story_auto_frontier", None) != frontier:
                state.connection.owned_story_auto_frontier = frontier
                refresh_group(session)
        state.connection.owned_story_poll_due = time.monotonic() + max(
            0.05, (min(deadlines) - now_ms) / 1000
        )


def refresh_group(session, *, npc_reference=None, settled_step=None):
    """Publish a newly unlocked actual native formation after its owning step."""
    state, runtime = session.state, session.runtime
    if not state.character.get("instance_id") or state.fight is not None:
        return
    from wakfu_server import dungeon_runtime
    from wakfu_server.combat_terrain import map_geometry
    from wakfu_server.owned_story_attack_menu import group_packets

    with runtime.STORE.connection() as db:
        configuration = _configuration(db, state.character)
        if configuration is None:
            return
        pool_spawns = []
        group = dungeon_runtime.ensure_current_room(
            db,
            runtime.COMBAT_GROUPS,
            state.character["instance_id"],
            map_geometry(state.character["map_id"]),
            quest_pool_spawns=pool_spawns,
        )
    for pool in pool_spawns:
        for packet in group_packets(
            runtime, pool["members"], group_id=pool["group_id"]
        ):
            runtime.WORLD.emit_location(
                state.character["map_id"], state.character["instance_id"], *packet
            )
    from wakfu_server.owned_story_encounters import BOVIS_MIMI_INTRO

    # Older saves already own a group hidden from the bootstrap snapshot.
    # Reveal that same group once on scene completion, including timer recovery.
    if group is not None and (
        group.get("replay") is False
        or (
            settled_step == BOVIS_MIMI_INTRO
            and state.character["map_id"] == 1002
            and group.get("room_order") == 3
            and group.get("status") == "available"
        )
    ):
        for packet in group_packets(
            runtime, group["members"], group_id=group["group_id"]
        ):
            runtime.WORLD.emit_location(
                state.character["map_id"], state.character["instance_id"], *packet
            )

    if group is not None:
        from wakfu_server import owned_story_admission

        packets = owned_story_admission.observe_room_available(
            runtime.STORE, state.character
        )
        if packets:
            with runtime.STORE.connection() as db:
                current = runtime.STORE.character(
                    state.account_id, state.character["id"], db
                )
                result = _result(
                    db,
                    runtime.STORE,
                    current,
                    dict(applied=True, packets=packets, step=None),
                )
            publish(session, result)

    if group is not None:
        from wakfu_server import owned_story_auto_start

        owned_story_auto_start.queue(
            session, group, configuration=configuration, npc_reference=npc_reference
        )


def handle_travel(session, configuration, *, source_allowed, in_fight):
    """Preserve native paid owned transfers and literal conditional story exits."""
    state, runtime = session.state, session.runtime
    if (
        configuration.get("topology", {}).get("owned_object_trials") is not None
        and configuration.get("topology", {}).get("owned_story_controller") is None
    ):
        from wakfu_server.application import owned_object_trial_dispatch

        return owned_object_trial_dispatch.handle_travel(
            session, configuration, source_allowed=source_allowed, in_fight=in_fight
        )
    from wakfu_server import (
        owned_quest_transfers,
        dungeon_runtime,
        dungeon_entry_access,
    )
    from wakfu_server.combat_terrain import map_geometry

    if (
        owned_quest_transfers.selection(configuration["topology"], state.body)
        is not None
    ):
        from wakfu_server import generic_transports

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
        session.deliver_dungeon_transitions(before_action=True)
        return True
    selected = controller.policy(configuration)
    if selected is None:
        return False
    if selected.get("native_links"):
        from wakfu_server import owned_story_native_links

        if owned_story_native_links.selected_link(selected, state.body) is not None:
            return owned_story_native_links.handle_session(
                session, source_allowed=source_allowed, in_fight=in_fight
            )
    from wakfu_server import (
        owned_story_exits,
        owned_cinematic_continuations,
        dungeon_exit,
    )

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
            authenticated = owned_story_exits.authenticate_exit(
                db, runtime.STORE, current, state.body, source_allowed=source_allowed
            )
            continuation = owned_cinematic_continuations.policy(
                authenticated["controller"]
            )
            if (
                continuation is not None
                and authenticated["destination"]["map_id"]
                == continuation["stage"]["map_id"]
            ):
                owned_cinematic_continuations.begin(
                    db,
                    runtime.STORE,
                    state.account_id,
                    state.generation,
                    current["id"],
                    state.body,
                    source_allowed=source_allowed,
                    in_fight=in_fight,
                )
            else:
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
            state.account_id, state.generation, state.character["id"]
        )
    session.deliver_dungeon_transitions(before_action=True)
    return True


def handle_interaction(session, *, interrupted_attack=None):
    try:
        from . import owned_object_trial_dispatch

        if owned_object_trial_dispatch.handle_interaction(session):
            return True
        return _handle_interaction(session, interrupted_attack=interrupted_attack)
    except ValueError as error:
        from wakfu_server.ecology_feedback import information

        session.runtime.record(
            event="owned_story_interaction_rejected",
            actor_id=session.state.character["id"],
            reason=str(error),
        )
        session.runtime.send(
            session.state.connection, session.state.service, *information(str(error))
        )
        return True


def stage_ready(session):
    """Start an owned cinematic stage only after its ordinary map bootstrap."""
    from wakfu_server import owned_cinematic_continuations

    state, runtime = session.state, session.runtime
    if (
        not owned_cinematic_continuations.owns_stage(state.character)
        or not state.loaded
    ):
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        with runtime.STORE.connection() as db:
            result = owned_cinematic_continuations.ready(
                db,
                runtime.STORE,
                state.account_id,
                state.generation,
                state.character["id"],
            )
    if result is None:
        return False
    state.connection.owned_cinematic_active = True
    state.connection.owned_cinematic_due_ms = result["due_ms"]
    runtime.send_batch(state.connection, state.service, result["packets"])
    return True


def stage_poll(session):
    """Retain the normal exit/outbox delivery on both sides of the native scene."""
    from wakfu_server.dungeon_transition_delivery import transition_quest_packets

    state, runtime = session.state, session.runtime
    if not getattr(state.connection, "owned_cinematic_active", False):
        return False
    from wakfu_server import owned_cinematic_continuations

    if state.character is None:
        state.connection.owned_cinematic_active = False
        return False
    if not owned_cinematic_continuations.owns_stage(state.character):
        state.connection.owned_cinematic_active = False
        return False
    if not state.loaded or state.fight is not None:
        return True
    if (
        int(runtime.STORE.now().timestamp() * 1000)
        < state.connection.owned_cinematic_due_ms
    ):
        return True
    from wakfu_server import owned_cinematic_continuations

    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        with runtime.STORE.connection() as db:
            result = owned_cinematic_continuations.finish(
                db,
                runtime.STORE,
                state.account_id,
                state.generation,
                state.character["id"],
            )
        if result is None:
            return True
        runtime.POSITIONS.rebind_selected(
            state.account_id, state.generation, state.character["id"]
        )
        runtime.send_batch(
            state.connection,
            state.service,
            transition_quest_packets(result["before_transition_packets"]),
        )
    state.connection.owned_cinematic_active = False
    session.deliver_dungeon_transitions(before_action=True)
    return True
