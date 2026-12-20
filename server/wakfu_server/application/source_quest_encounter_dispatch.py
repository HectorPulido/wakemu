"""Source quest actions reuse the normal owned session and combat constructor."""

import struct
import time


def _apply(session, result):
    state, runtime = session.state, session.runtime
    state.character = result["character"]
    if result.get("relocated"):
        state.position = {key: state.character[key] for key in ("x", "y", "z")}
        state.movement_state = runtime.Movement(state.position)
        runtime.POSITIONS.rebind_selected(
            state.account_id, state.generation, state.character["id"]
        )
        for packet in result["packets"]:
            if packet[0] == 13530:
                runtime.WORLD.update(
                    state.generation, state.character, *packet, include_sender=False
                )
        session.mark_static_sync_pending()
    state.quest_source_ticket = result.get("ticket")
    if result["packets"]:
        session.publish_settled_quest_packets(result["packets"])
    target = result["target"]
    if target is None:
        return
    swap = result.get("speaker_swap")
    if swap is not None:
        from wakfu_server.combat_monster_world import remove_message

        speaker, members = swap
        runtime.send(state.connection, state.service, *remove_message([speaker]))
    runtime.send(state.connection, state.service, *result["scene_packet"])
    if result.get("manual_attack"):
        for update in result.get("scene_updates", ()):
            runtime.send(state.connection, state.service, *update)
        return
    # Reuse the normal session dispatch queue, so request-local admission
    # fields are initialized through the same path as a genuine attack.
    state.pending_guardian_attack = struct.pack(
        ">qiihB", target["id"], target["x"], target["y"], target["z"], 0
    )
    if swap is not None:
        state.quest_source_approach = (
            state.generation,
            tuple(state.character[k] for k in ("id", "map_id", "instance_id")),
            state.pending_guardian_attack,
            speaker,
            members,
        )


def _finish_approach(session, swap):
    """Reverse a cancelled approach. A real battle owns its normal scene return."""
    state, runtime = session.state, session.runtime
    generation, owner, attack, speaker, members = swap
    if (
        not state.loaded
        or state.character is None
        or generation != state.generation
        or owner != tuple(state.character[k] for k in ("id", "map_id", "instance_id"))
        or state.fight is not None
    ):
        state.quest_source_approach = None
        return
    walking = state.pending_actor_approach
    if state.pending_guardian_attack == attack or (
        walking and walking["opcode"] == 13130 and walking["body"] == attack
    ):
        return
    from wakfu_server import npc_world
    from wakfu_server.combat_monster_world import remove_message

    with runtime.STORE.connection() as db:
        rows = npc_world.load_scene(
            db, owner[1], owner[2], character=state.character, store=runtime.STORE
        )
    packets = [remove_message(members)]
    packets.extend(npc_world.spawn(row) for row in rows if row["actor_id"] == speaker)
    runtime.send_batch(state.connection, state.service, packets)
    state.quest_source_approach = None


def moogrr_contest(session):
    from wakfu_server.achievements import amakna_moogrr_contest

    state, runtime = session.state, session.runtime
    reply = (
        state.npc_dialogue_session,
        state.character,
        state.body,
        state.outcome["packets"],
    )
    if not amakna_moogrr_contest.accepted(*reply):
        return
    if not state.loaded or session.environment_blocked():
        raise ValueError("The Moogrr contest requires a ready scene")
    result = amakna_moogrr_contest.start(
        runtime.STORE,
        runtime.COMBAT_GROUPS,
        state.account_id,
        state.generation,
        state.character,
        state.npc_dialogue_session,
        state.body,
        state.outcome["packets"],
    )
    _apply(session, result)


def ghost_dialogue(session):
    """Use only the already accepted qualified terminal dialogue result."""
    from wakfu_server.achievements import pandalucia_ghost_ambush

    state, runtime = session.state, session.runtime
    if not pandalucia_ghost_ambush.accepted(
        state.npc_dialogue_session,
        state.character,
        state.body,
        state.outcome["packets"],
    ):
        return
    if not state.loaded or session.environment_blocked():
        raise ValueError("The Ghost ambush requires a ready scene")
    result = pandalucia_ghost_ambush.start(
        runtime.STORE,
        runtime.COMBAT_GROUPS,
        state.account_id,
        state.generation,
        state.character,
        state.npc_dialogue_session,
        state.body,
        state.outcome["packets"],
    )
    _apply(session, result)


def kelba_bridge_dialogue(session):
    from wakfu_server.achievements import kelba_mercenary_smuggler

    state, runtime = session.state, session.runtime
    npc_session, packets = state.npc_dialogue_session, state.outcome["packets"]
    if not kelba_mercenary_smuggler.accepted(
        npc_session, state.character, state.body, packets
    ):
        return
    if not state.loaded or session.environment_blocked():
        raise ValueError("The Kelba bridge encounter requires a ready scene")
    result = kelba_mercenary_smuggler.start(
        runtime.STORE,
        runtime.COMBAT_GROUPS,
        state.account_id,
        state.generation,
        state.character,
        npc_session,
        state.body,
        packets,
    )
    _apply(session, result)


def sylargh_dialogue(session):
    from wakfu_server.achievements import sadida_sylargh_encounter

    state, runtime = session.state, session.runtime
    if not sadida_sylargh_encounter.accepted(
        state.npc_dialogue_session,
        state.character,
        state.body,
        state.outcome["packets"],
    ):
        return
    if not state.loaded or session.environment_blocked():
        raise ValueError("The Sylargh encounter requires a ready scene")
    result = sadida_sylargh_encounter.start(
        runtime.STORE,
        runtime.COMBAT_GROUPS,
        state.account_id,
        state.generation,
        state.character,
        state.npc_dialogue_session,
        state.body,
        state.outcome["packets"],
    )
    _apply(session, result)


def eminence_dialogue(session):
    from wakfu_server.achievements import srambad_eminence_encounter

    state, runtime = session.state, session.runtime
    if not srambad_eminence_encounter.accepted(
        state.npc_dialogue_session,
        state.character,
        state.body,
        state.outcome["packets"],
    ):
        return
    if not state.loaded or session.environment_blocked():
        raise ValueError("The Éminence rescue requires a ready scene")
    result = srambad_eminence_encounter.start(
        runtime.STORE,
        runtime.COMBAT_GROUPS,
        state.account_id,
        state.generation,
        state.character,
        state.npc_dialogue_session,
        state.body,
        state.outcome["packets"],
    )
    _apply(session, result)


def handle(session, *, walk=None):
    from wakfu_server.achievements import source_quest_encounters

    state, runtime = session.state, session.runtime
    if walk is None and not source_quest_encounters.recognizes(
        state.character["map_id"], state.body
    ):
        return False
    if getattr(state, "quest_source_ticket", None) is not None:
        return True
    from psycopg import Error as DatabaseError
    from psycopg_pool import PoolTimeout
    from wakfu_server.ecology_feedback import information

    try:
        if walk is not None:
            origin, approved = walk
            body = source_quest_encounters.walkon_floor_request(
                state.character, origin, approved
            )
            if body is None or not state.loaded or state.environment_ticket is not None:
                return False
        else:
            body = state.body
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            blocked = (
                session.environment_blocked() or state.environment_ticket is not None
            )
            if walk is not None and blocked:
                return False
            if walk is None:
                approved = getattr(
                    getattr(state, "movement_state", None), "approved", ()
                )
            result = source_quest_encounters.interact(
                runtime.STORE,
                runtime.COMBAT_GROUPS,
                state.account_id,
                state.generation,
                state.character,
                body,
                loaded=state.loaded,
                blocked=blocked,
                approved_positions=tuple(approved),
            )
            if not result["handled"]:
                return False
            _apply(session, result)
            return True
    except (ValueError, DatabaseError, PoolTimeout) as error:
        runtime.record(
            event="quest_source_interaction_rejected",
            actor_id=state.character["id"],
            reason=(
                str(error) if isinstance(error, ValueError) else type(error).__name__
            ),
        )
        runtime.send(
            state.connection,
            state.service,
            *information(
                "This interaction is unavailable. Move next to the object and try again."
            ),
        )
        return True


def poll(session):
    """Finish the reviewed source delay; untouched sessions do no extra SQL."""
    state, runtime = session.state, session.runtime
    swap = getattr(state, "quest_source_approach", None)
    if swap is not None:
        _finish_approach(session, swap)
    ticket = getattr(state, "quest_source_ticket", None)
    if isinstance(ticket, dict) and ticket.get("schema") in (
        "owned-generic-entry-ticket-v1",
        "native-generic-reward-operation-v1",
    ):
        from . import owned_story_generic_entry_dispatch

        return owned_story_generic_entry_dispatch.poll(session)
    if ticket is None or time.monotonic() < getattr(
        state, "quest_source_poll_after", 0
    ):
        return False
    if (
        int(runtime.STORE.now().timestamp() * 1000) < ticket["due_ms"]
        and getattr(state, "quest_source_opening_ack", None) != ticket["token"]
    ):
        return False
    from psycopg import Error as DatabaseError
    from psycopg_pool import PoolTimeout
    from wakfu_server.achievements import source_quest_encounters

    try:
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            result = source_quest_encounters.complete_operation(
                runtime.STORE,
                runtime.COMBAT_GROUPS,
                state.account_id,
                state.generation,
                state.character,
                ticket,
                loaded=state.loaded,
                blocked=session.environment_blocked(allow_source=True)
                or state.environment_ticket is not None,
            )
            _apply(session, result)
        return True
    except (DatabaseError, PoolTimeout) as error:
        state.quest_source_poll_after = time.monotonic() + 1
        runtime.record(
            event="quest_source_operation_retry",
            actor_id=state.character["id"],
            reason=str(error),
        )
        return False
    except ValueError as error:
        state.quest_source_ticket = None
        runtime.record(
            event="quest_source_operation_cancelled",
            actor_id=state.character["id"],
            reason=str(error),
        )
        return False


def handle_callback(session, event):
    """A matching offered movie can end early; this grants no quest victory."""
    state, runtime = session.state, session.runtime
    ticket = getattr(state, "quest_source_ticket", None)
    if ticket is None or ticket.get("opening_shown") is not True:
        return False
    from wakfu_server.achievements import source_quest_encounters as source

    row = next(
        (r for r in source._all_bindings() if r["id"] == ticket.get("binding")), None
    )
    opening = None if row is None else (row.get("scenario") or {}).get("opening")
    if opening is None or event != opening["event"]:
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        source.acknowledge_opening(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            ticket,
            event,
        )
    state.quest_source_opening_ack = ticket["token"]
    state.quest_source_poll_after = 0
    poll(session)
    return True
