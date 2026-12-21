"""Selection-time party synchronization for the empty route-6 OA packet.

ciu.eDm sends OA once. In the reference session OA precedes cDt (14689)
and has no standalone acknowledgement. The association with the party
family is inferred from the route-6 Or..OA messages. Use the existing
OE (1184) roster on join and never send a synthetic empty group.
"""
from .dispatch_result import DispatchResult


def _record(runtime, character_id, result):
    runtime.record(
        event="party_bootstrap",
        opcode=1026,
        actor_id=character_id,
        result="deferred" if result is None else "roster" if result else "solo",
    )


def refresh_at_join(runtime, connection, generation, character):
    """The initial join owns publication even when a cached client omits OA."""
    key = (character["account_id"], generation, character["id"])
    requested = getattr(connection, "pending_party_bootstrap", None) == key
    connection.pending_party_bootstrap = None
    result = runtime.refresh_party(generation, character)
    if requested:
        _record(runtime, character["id"], result)


def handle(session, payload):
    state = session.state
    runtime = session.runtime
    if payload != b"":
        runtime.record(
            event="request_rejected",
            opcode=1026,
            reason="Expected an empty party bootstrap request",
        )
        return DispatchResult.CONTINUE
    if state.character["account_id"] != state.account_id:
        runtime.record(
            event="request_rejected",
            opcode=1026,
            reason="Party bootstrap owner mismatch",
        )
        return DispatchResult.CONTINUE
    key = (state.account_id, state.generation, state.character["id"])
    connection = state.connection
    if not state.loaded:
        # No World binding yet. Defer until heroes, companions and the
        # selected lease are all available to the normal party publisher.
        connection.pending_party_bootstrap = key
        return DispatchResult.FALLTHROUGH

    # Membership can change without a new selection. Check the live binding
    # and current party revision before deciding whether to retry delivery.
    result = runtime.refresh_party(
        state.generation, state.character, recipient_only=True
    )
    _record(runtime, state.character["id"], result)
    return DispatchResult.FALLTHROUGH
