"""Frozen PostgreSQL placement duration and a session-local monotonic deadline."""

import math


def duration(store):
    with store.connection() as db:
        row = db.execute(
            "SELECT value FROM settings WHERE name='combat_placement_duration_ms'"
        ).fetchone()
    value = None if row is None else row["value"]
    if type(value) is not int or not 1000 <= value <= 300000:
        raise ValueError("Invalid PostgreSQL placement duration")
    return value


class Deadline:
    def __init__(self):
        self.fight_id = self.until = self.recovery_due = None

    def start(self, fight_id, duration_ms, now, *, native=False):
        # Captured scripted encounters can publish a ten-minute placement.
        # Ordinary PostgreSQL settings retain their existing five-minute cap.
        maximum = 600000 if native is True else 300000
        if (
            type(fight_id) is not int
            or fight_id <= 0
            or type(duration_ms) is not int
            or type(native) is not bool
            or not 1000 <= duration_ms <= maximum
            or not math.isfinite(now)
        ):
            raise ValueError("Invalid placement deadline")
        self.fight_id = fight_id
        self.until = now + duration_ms / 1000
        self.recovery_due = None

    def take_expired(self, fight, now):
        if not math.isfinite(now):
            raise ValueError("Invalid placement clock")
        if fight is None or fight.id != self.fight_id or fight.phase != "placement":
            self.fight_id = self.until = self.recovery_due = None
            return False
        if self.until is None or now < self.until:
            return False
        # Claim once before initialization. A rejected initialization is logged;
        # manual Ready remains available without a retry storm on every packet.
        self.until = None
        # Leave a final reconnect window after the normal Ready deadline.
        self.recovery_due = now + 10.0
        return True

    def poll_recovery(self, fight, now):
        if (
            self.recovery_due is None
            or now < self.recovery_due
            or fight is None
            or fight.id != self.fight_id
            or fight.phase != "placement"
        ):
            return False
        self.recovery_due = now + 2.0
        return True


def missing_ready_owner(shared, session):
    """Check under Fight, including after draining a pending checkpoint."""
    if (
        shared.fight.phase != "placement"
        or getattr(shared, "is_duel", False)
        or shared.disconnect_abort_pending
        or shared.settlement_ready
        or shared.pending_publication_recoveries
        or shared.publication_recovery_origins
        or shared.participants.get(session.account_id) != session
        or session.account_id not in shared.connected
    ):
        return False
    return any(
        account not in shared.connected
        and account not in shared.fight.ready_owners
        and account not in shared.withdrawals
        and account not in shared.returned
        for account in shared.participants
    )
