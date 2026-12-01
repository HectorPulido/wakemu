"""Authenticate and publish the local sanctuary alignment on normal world chat."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import misty_sanctuary_controller
from wakfu_server.position_buffer import PositionOwnerBusy


def handle(app, text):
    state, runtime = app.state, app.runtime
    arguments = text.lower().split()[1:]
    try:
        if arguments not in ([], ["tune"], ["reset"]):
            raise ValueError("Use !sanctuary, !sanctuary tune or !sanctuary reset.")
        if (
            not state.loaded
            or app.environment_blocked()
            or state.environment_ticket is not None
            or app.environment_actor_is_hero()
        ):
            raise ValueError("The party leader must be ready in the sanctuary.")
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            message, spawn = misty_sanctuary_controller.align(
                runtime.STORE,
                runtime.COMBAT_GROUPS,
                state.account_id,
                state.generation,
                {**state.character, **state.position},
                arguments[0] if arguments else "status",
            )
        if spawn is not None:
            runtime.publish_available_group(*spawn)
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        message = "The sanctuary is temporarily unavailable."
    except ValueError as error:
        message = str(error)
    runtime.send(state.connection, state.service, *state.information(message))
