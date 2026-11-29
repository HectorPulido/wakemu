"""Publish and consume Pandora's owner-only Temple ledger through World."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import pandora_research_ledger as ledger
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy


def sync(app):
    state, runtime = app.state, app.runtime
    connection = state.connection
    if not ledger.public_temple(state.character):
        connection.pandora_ledger_owner = None
        return
    owner = (state.generation, state.character["id"])
    with runtime.STORE.connection() as db:
        packets = ledger.scene_packets(db, state.character)
    if not packets and getattr(connection, "pandora_ledger_owner", None) == owner:
        packets = ledger.remove_packets()
    runtime.send_batch(connection, state.service, packets)
    connection.pandora_ledger_owner = (
        owner if packets and packets[0][0] == 13664 else None
    )


def handle(app):
    state, runtime = app.state, app.runtime
    if not ledger.recognizes(state.body):
        return False
    try:
        if getattr(state.connection, "pandora_ledger_owner", None) != (
            state.generation,
            state.character["id"],
        ):
            raise ValueError("The research ledger is unavailable.")
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            packets = ledger.read(
                runtime.STORE,
                state.account_id,
                state.generation,
                state.character,
                state.body,
                loaded=state.loaded,
                blocked=app.environment_blocked()
                or state.environment_ticket is not None,
            )
        app.publish_settled_quest_packets(packets)
        runtime.send_batch(state.connection, state.service, ledger.remove_packets())
        state.connection.pandora_ledger_owner = None
        message = (
            "The ledger notes a mismatch between the portal's two alignment marks."
        )
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        message = "The research ledger is temporarily unavailable."
    except ValueError as error:
        message = str(error)
    runtime.send(state.connection, state.service, *information(message))
    return True
