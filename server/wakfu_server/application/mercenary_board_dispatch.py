"""Narrow session bridge for the original mercenary board UI protocol."""

from dataclasses import dataclass
import time

from .dispatch_result import DispatchResult

_WALK_WINDOW = 20.0
_ACTIVATE_GRACE = 2.5


@dataclass(frozen=True)
class PendingSelection:
    owner_position: tuple
    expected_board: tuple
    body: bytes
    deadline: float


def _scope(state):
    current = state.character
    if current is None:
        return None
    return (
        state.account_id,
        state.generation,
        current["id"],
        current["map_id"],
        current["instance_id"],
        current["x"],
        current["y"],
        current["z"],
    )


def _reject(session, reason):
    from wakfu_server.ecology_feedback import information

    state, runtime = session.state, session.runtime
    runtime.record(
        event="native_mercenary_rejected", actor_id=state.character["id"], reason=reason
    )
    runtime.send(
        state.connection,
        state.service,
        *information(
            "This contract is unavailable. Reopen the mercenary board "
            "and choose an available contract."
        ),
    )


def expire_pending(session, *, cancel=False):
    state = session.state
    pending = getattr(state, "pending_mercenary_selection", None)
    if pending is not None and (cancel or time.monotonic() >= pending.deadline):
        state.pending_mercenary_selection = None
        if _scope(state) == pending.owner_position:
            _reject(session, "Mercenary selection lacked a matching board activation")


def dispatch(session):
    """Return None for other packets; caller supplies the existing loaded gate."""
    from psycopg import Error as DatabaseError
    from psycopg_pool import PoolTimeout
    from wakfu_server import mercenary_boards

    state, runtime = session.state, session.runtime
    selecting = state.opcode == 12864
    if not selecting and not (
        state.opcode == 12870 and mercenary_boards.recognizes(state.body)
    ):
        return None
    offer = getattr(state, "mercenary_board_offer", None)
    state.mercenary_board_offer = None
    pending = getattr(state, "pending_mercenary_selection", None)
    state.pending_mercenary_selection = None
    walked = getattr(state, "mercenary_board_walk", None)
    state.mercenary_board_walk = None
    try:
        if session.environment_blocked() or state.environment_ticket is not None:
            raise ValueError("Mercenary board interaction is unavailable now")
        now = time.monotonic()
        if selecting and pending is not None:
            if (
                now < pending.deadline
                and pending.owner_position == _scope(state)
                and pending.body == state.body
            ):
                state.pending_mercenary_selection = pending
                return DispatchResult.CONTINUE
            raise ValueError("Conflicting early mercenary selections")
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(account_id=state.account_id)
            args = runtime.STORE, state.account_id, state.generation, state.character
            body = state.body
            if (
                selecting
                and offer is None
                and walked is not None
                and 0 <= now - walked[0] <= _WALK_WINDOW
                and walked[1] is state.movement_state
            ):
                # During a native auto-walk bEY can open the dialog just before
                # cpF arrives. Only a subsequent real ACTIVATE can authorize it.
                candidate = mercenary_boards.early_selection(*args, body)
                if candidate is not None:
                    state.pending_mercenary_selection = PendingSelection(
                        _scope(state), candidate, body, now + _ACTIVATE_GRACE
                    )
                    return DispatchResult.CONTINUE
            if not selecting:
                offer = mercenary_boards.open_board(*args, body)
                if offer is None:
                    raise ValueError(
                        "Mercenary board has no published playable contracts"
                    )
                if pending is not None:
                    if (
                        now < pending.deadline
                        and pending.owner_position == _scope(state)
                        and pending.expected_board
                        == (offer.board_id, offer.wire_action, offer.source_sha256)
                    ):
                        selecting, body = True, pending.body
                    else:
                        _reject(session, "Late or unrelated mercenary board activation")
            packets = mercenary_boards.select(*args, offer, body) if selecting else []
            # The same menu remains open. Never refresh expiry on selection.
            state.mercenary_board_offer = offer
        session.publish_settled_quest_packets(packets)
        runtime.record(
            event=(
                "native_mercenary_selection" if selecting else "native_mercenary_offer"
            ),
            actor_id=state.character["id"],
            packets=len(packets),
        )
    except (ValueError, DatabaseError, PoolTimeout) as error:
        _reject(
            session,
            str(error) if isinstance(error, ValueError) else type(error).__name__,
        )
    return DispatchResult.CONTINUE
