"""Eligibility for idempotent settlement retries on a live owner heartbeat."""


def pending_terminal_settlement(shared):
    if shared is None or getattr(shared, "settlement_ready", False):
        return False
    fight = shared.fight
    if fight.phase != "finished" or fight.winner not in (0, 1):
        return False
    # Explicit surrender has its own durable no-reward cleanup/ACK lifecycle.
    if getattr(shared.runtime, "abandon_owner", None) is not None:
        return False
    return getattr(shared.runtime, "awaiting_ack", None) is None


def order_checkpoint_ready(shared, session, writer):
    """Fence a qualifying final score before the normal reward transaction."""
    from .achievements.native_order_trials import qualifies
    from .native_order_trial_checkpoint import validate

    with shared.lock:
        fight = shared.fight
        document = getattr(fight, "native_order_trial", None)
        if document is None or shared.settlement_ready:
            return True
        if getattr(shared.runtime, "abandon_owner", None) is not None:
            return True  # Explicit withdrawal has its own acceptance boundary.
        if not pending_terminal_settlement(shared) or shared.ack.turn is not None:
            return False
        proof, rules, state = validate(document, encounter_id=fight.id, replay=False)
        if not qualifies(state, rules):
            return True
        if shared.participants.get(session.account_id) != session or (
            proof.account_id,
            proof.owner_id,
        ) != (session.account_id, session.character_id):
            raise ValueError("Order checkpoint requires the current participant")
        # An AI escape can finish after the last player checkpoint. Queue the
        # accepted fight once per publication, without marking it ended before
        # rewards commit. Let the existing idle retry observe the worker commit.
        key = (shared.sequence, session)
        if getattr(shared, "order_checkpoint_submission", None) != key:
            writer.submit(shared, session.account_id, session.generation)
            shared.order_checkpoint_submission = key
    return writer.flush_fight(fight.id, timeout=0)
