"""Re-use the standard fenced public crossing and scene refresh for the pit."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import misty_isle_desolation_escape as escape
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy


def handle(app):
    state, runtime = app.state, app.runtime
    if not escape.requested(state.character, state.body):
        return False
    try:
        if (
            not state.loaded
            or app.environment_blocked()
            or state.environment_ticket is not None
        ):
            raise ValueError("The mechanism is unavailable during another action.")
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            route, saved, packets = escape.cross(
                runtime.STORE,
                state.account_id,
                state.generation,
                {**state.character, **state.position},
            )
            app.publish_public_transport(
                route,
                saved,
                generic_route=True,
                before_bootstrap=lambda: app.publish_settled_quest_packets(packets),
            )
        message = "Follow the passage to the far exit."
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        message = "The escape mechanism is temporarily unavailable."
    except ValueError as error:
        message = str(error)
    runtime.send(state.connection, state.service, *information(message))
    return True
