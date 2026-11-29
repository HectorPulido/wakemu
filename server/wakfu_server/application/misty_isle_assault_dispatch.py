"""Dispatch the explicitly authored assault route as ordinary selected-owner actions."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import misty_isle_assault
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy

from . import source_quest_encounter_dispatch


def handle(app, text):
    state, runtime = app.state, app.runtime
    parts = text.lower().split()
    notice = "Use !assault begin, meet, challenge or regroup at its marked station."
    try:
        if len(parts) == 2:
            action = parts[1]
            if (
                not state.loaded
                or app.environment_blocked()
                or state.environment_ticket is not None
                or getattr(state, "quest_source_ticket", None) is not None
                or getattr(state, "pending_guardian_attack", None) is not None
            ):
                raise ValueError("Finish your current action first.")
            with runtime.POSITIONS.account_barrier(state.account_id):
                runtime.flush_positions(
                    account_id=state.account_id,
                    generation=state.generation,
                    character_id=state.character["id"],
                )
                location = {**state.character, **state.position}
                if action == "challenge":
                    from wakfu_server.achievements import source_quest_encounters

                    result = source_quest_encounters.start_misty_nox(
                        runtime.STORE,
                        runtime.COMBAT_GROUPS,
                        state.account_id,
                        state.generation,
                        location,
                    )
                    source_quest_encounter_dispatch._apply(app, result)
                    return
                packets, travel, notice = misty_isle_assault.perform(
                    runtime.STORE, state.account_id, state.generation, location, action
                )
                if travel is None:
                    app.publish_settled_quest_packets(packets)
                else:
                    saved, direction = travel
                    app.publish_public_transport(
                        {"direction": direction},
                        saved,
                        generic_route=True,
                        before_bootstrap=lambda: app.publish_settled_quest_packets(
                            packets
                        ),
                    )
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        notice = "The assault action is temporarily unavailable."
    except ValueError as error:
        notice = str(error)
    runtime.send(state.connection, state.service, *information(notice))
