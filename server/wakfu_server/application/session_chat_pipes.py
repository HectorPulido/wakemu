"""Client chat filters (NN). Neither subscription operation expects a reply."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from .dispatch_result import DispatchResult


def handle(session, payload):
    state = session.state
    try:
        if (
            state.opcode not in (649, 677)
            or type(payload) is not bytes
            or len(payload) != 4
        ):
            raise ValueError("Invalid chat subscription request")
        session.runtime.CHANNELS.set_subscription(
            state.account_id,
            state.generation,
            state.character["id"],
            int.from_bytes(payload, "big", signed=True),
            enabled=state.opcode == 649,
        )
    except (ValueError, DatabaseError, PoolTimeout) as error:
        session.runtime.record(
            event="request_rejected",
            opcode=state.opcode,
            reason=str(error)
            if isinstance(error, ValueError)
            else type(error).__name__,
        )
    return DispatchResult.CONTINUE
