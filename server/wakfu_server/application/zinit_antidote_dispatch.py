"""Offer and finish antidote presentations on one World session."""

import struct
import time

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server.position_buffer import PositionOwnerBusy
from wakfu_server import npc_dialogue, zinit_antidote_stage as stage


def handle_dialogue(app):
    state, runtime = app.state, app.runtime
    if (
        state.character.get("map_id") != stage.MAP["map_id"]
        or state.character.get("instance_id") != 0
        or state.combat_session is not None
    ):
        return
    session = state.npc_dialogue_session
    if getattr(session, "quest_conversation_actor_id", None) != stage.ACTOR:
        return
    if getattr(state.connection, "zinit_pending_antidote", None) is not None:
        return
    for candidate in stage.STAGES:
        if state.opcode == 12058 and state.body != struct.pack(
            ">ii", candidate.node, candidate.choice
        ):
            continue
        offered = stage.offer(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            stage=candidate,
        )
        if offered is not None:
            break
    else:
        return
    if session.node_id is not None:
        runtime.send(
            state.connection, state.service, *npc_dialogue.disabled_response(session)
        )
    runtime.send(
        state.connection, state.service, *stage.presentation_packet(offered.stage)
    )
    state.connection.zinit_pending_antidote = offered


def settle(app, *, callback=None):
    state, runtime = app.state, app.runtime
    pending = getattr(state.connection, "zinit_pending_antidote", None)
    if pending is None:
        return False
    if (
        state.character is None
        or (state.account_id, state.character["id"], state.generation)
        != (pending.account_id, pending.actor_id, pending.generation)
        or not stage.placement_allowed(state.character)
    ):
        state.connection.zinit_pending_antidote = None
        return False
    if callback is not None and callback != pending.stage.finish:
        return False
    if (
        not state.loaded
        or state.fight is not None
        or state.combat_session is not None
        or state.spectator_session is not None
        or time.monotonic() < pending.deadline
    ):
        return callback is not None
    try:
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            packets = stage.finish(
                runtime.STORE,
                state.account_id,
                state.generation,
                state.character,
                pending,
                callback=callback,
            )
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        state.connection.zinit_pending_antidote = None
        _feedback(app, "Return to Otomai to resume the antidote.")
        return True
    except ValueError as error:
        state.connection.zinit_pending_antidote = None
        _feedback(app, str(error))
        return True
    if packets is None:
        return False
    state.connection.zinit_pending_antidote = None
    app.publish_settled_quest_packets(packets)
    return True


def _feedback(app, message):
    from wakfu_server.ecology_feedback import information

    app.runtime.send(app.state.connection, app.state.service, *information(message))
