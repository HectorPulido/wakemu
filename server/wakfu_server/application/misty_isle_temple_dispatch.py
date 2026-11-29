"""World adapter for the original local temple inspection command."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import misty_isle_temple
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy

from . import source_quest_encounter_dispatch


def handle(app, text):
    state, runtime = app.state, app.runtime
    try:
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            location = {**state.character, **state.position}
            blocked = app.environment_blocked() or state.environment_ticket is not None
            if text.lower().split() == ["!relics", "challenge"]:
                from wakfu_server.achievements import source_quest_encounters

                if (
                    not state.loaded
                    or blocked
                    or getattr(state, "quest_source_ticket", None) is not None
                    or getattr(state, "pending_guardian_attack", None) is not None
                ):
                    raise ValueError(
                        "Finish your current action before challenging Bulak."
                    )
                result = source_quest_encounters.start_temple_bulak(
                    runtime.STORE,
                    runtime.COMBAT_GROUPS,
                    state.account_id,
                    state.generation,
                    location,
                )
                source_quest_encounter_dispatch._apply(app, result)
                messages = []
            else:
                packets, messages = misty_isle_temple.receive(
                    runtime.STORE,
                    state.account_id,
                    state.generation,
                    location,
                    text,
                    loaded=state.loaded,
                    blocked=blocked,
                )
                app.publish_settled_quest_packets(packets)
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        messages = ["The relic action is temporarily unavailable."]
    except ValueError as error:
        messages = [str(error)]
    for message in messages:
        runtime.send(state.connection, state.service, *information(message))
