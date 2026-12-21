"""Native coX13332/cvn12053 recovery from actual owned timeline snapshots."""

import struct


def can_restore_round_boundary(fight):
    # Tc.bhP promotes the next order and resets its cursor to -1.
    # This must reproduce the exact board just before the first preparation.
    return (
        fight.native_timeline_round > 1
        and fight.turn_index == 0
        and getattr(fight, "native_base_turn_order", None) in (None, fight.order)
    )


def timeline(
    fight,
    *,
    deadline_ms,
    bonus_counts=None,
    excluded_actor_ids=(),
    new_turn=False,
    before_round_advance=False,
    pending_start_packets=(),
    pending_summon_animations=(),
):
    if type(new_turn) is not bool or type(before_round_advance) is not bool:
        raise ValueError("Invalid native recovery turn phase")
    if fight.phase != "active" or fight.current is None:
        raise ValueError("Recovery requires an active fight")
    if not isinstance(excluded_actor_ids, (tuple, list, set, frozenset)):
        raise ValueError("Invalid initial recovery actor projection")
    if any(type(identity) is not int for identity in excluded_actor_ids):
        raise ValueError("Invalid initial recovery actor projection")
    if len(excluded_actor_ids) != len(set(excluded_actor_ids)):
        raise ValueError("Invalid initial recovery actor projection")
    excluded = set(excluded_actor_ids)
    from .combat_snapshot_actor_visibility import hidden_snapshot_actor_ids

    hidden = hidden_snapshot_actor_ids(fight)
    actors = [actor for actor in fight.actors.values() if actor.id not in hidden]
    if excluded:
        registrations = getattr(fight, "native_summon_registrations", {})
        deliveries = getattr(fight, "native_summon_creation_deliveries", {})
        order_ids = set(fight.order)
        progress_ids = set(getattr(fight, "native_timeline_member_counters", {}))
        progress_ids = {
            int(identity)
            for identity in progress_ids
            if str(identity).lstrip("-").isdigit()
        }
        for identity in excluded:
            actor = fight.actors.get(identity)
            registration = registrations.get(identity)
            delivery = deliveries.get(identity)
            properties = (
                registration.get("fight_properties")
                if isinstance(registration, dict)
                else None
            )
            is_timeline_member = (
                isinstance(properties, (tuple, list, set, frozenset))
                and 114 not in properties
            )
            try:
                birth_payload = bytes.fromhex(delivery.get("payload_hex", ""))
            except (AttributeError, TypeError, ValueError):
                birth_payload = b""
            # A lethal START may select a summon born in that very callback.
            # Only an exact, still unpublished 307 can supply the next actor
            # between this BETWEEN snapshot and its native preparation.
            if (
                actor is None
                or (
                    identity == fight.current.id
                    and not (
                        new_turn
                        and fight.turn_id > 1
                        and is_timeline_member
                        and birth_payload[13:17] == struct.pack(">i", 307)
                        and pending_start_packets.count((12613, birth_payload)) == 1
                    )
                )
                or not isinstance(registration, dict)
                or registration.get("actor_id") != identity
                or not isinstance(properties, (tuple, list, set, frozenset))
                or not isinstance(delivery, dict)
                or delivery.get("opcode") != 12613
                or not birth_payload
                or not getattr(actor, "native_summon_source", None)
                or (
                    is_timeline_member
                    and (identity not in order_ids or identity not in progress_ids)
                )
                or (
                    not is_timeline_member
                    and (identity in order_ids or identity in progress_ids)
                )
            ):
                raise ValueError("Unverified initial summon recovery exclusion")
        actors = [actor for actor in actors if actor.id not in excluded]
    from .combat_timeline_snapshot import counters

    progress = {
        identity: value
        for identity, value in counters(fight).items()
        if int(identity) not in excluded
    }
    members = {int(identity) for identity in progress}
    order = [identity for identity in fight.order if identity not in excluded]
    if (
        len(actors) > 127
        or not order
        or len(order) > 127
        or set(order) != members
        or any(
            identity not in fight.actors or fight.actors[identity].hp <= 0
            for identity in members
        )
    ):
        raise ValueError("Inconsistent live native timeline members")
    # PB114 creatures remain in the complete fight roster, but never Tc/SY.
    for actor in actors:
        if (
            actor.hp > 0
            and not getattr(actor, "pve_withdrawn", False)
            and actor.id not in members
            and 114 not in getattr(actor, "native_fight_properties", ())
        ):
            registration = getattr(fight, "native_summon_registrations", {}).get(
                actor.id
            )
            if registration is None or 114 not in registration["fight_properties"]:
                raise ValueError("Live actor lacks authoritative timeline membership")
    round_number = getattr(fight, "native_timeline_round", None)
    if (
        type(round_number) is not int
        or not -32768 <= round_number <= 32767
        or not 0 < fight.turn_id < 2**31
    ):
        raise ValueError("Invalid live native timeline counters")
    if before_round_advance:
        if not new_turn or excluded or not can_restore_round_boundary(fight):
            raise ValueError("Invalid native round boundary recovery")
        # SU.bhO requires BETWEEN with no fighters left. The following
        # 13477 advances the round and notifies currentTableTurn exactly once.
        round_number -= 1
    # A new turn must run both native preparation (SU.eD) and begin (SU.eE).
    # Restore BETWEEN with the cursor immediately before the owned successor:
    # eD validates the next identity, advances Tc.bin and notifies the selected
    # fighter/controller. eE then increments the global turn exactly once.
    # An ongoing recovery keeps ON and must replay neither boundary.
    out = struct.pack(
        ">hiBq",
        round_number,
        fight.turn_id - int(new_turn),
        2 if new_turn else 1,
        deadline_ms,
    )
    next_order = getattr(fight, "native_base_turn_order", None)
    next_order = (
        order
        if next_order is None
        else [identity for identity in next_order if identity not in excluded]
    )
    if set(next_order) != members or len(next_order) > 127:
        raise ValueError("Inconsistent next-round native order")
    for identities in (order, next_order):
        out += struct.pack(">b", len(identities)) + b"".join(
            struct.pack(">q", identity) for identity in identities
        )
    out += struct.pack(">b", len(progress)) + b"".join(
        struct.pack(">qh", int(identity), value) for identity, value in progress.items()
    )
    if (
        not 0 <= fight.turn_index < len(fight.order)
        or fight.order[fight.turn_index] != fight.current.id
    ):
        raise ValueError("Inconsistent current native timeline slot")
    projected_turn_index = sum(
        1 for identity in fight.order[: fight.turn_index] if identity not in excluded
    )
    cursor = (
        len(order) - 1 if before_round_advance else projected_turn_index - int(new_turn)
    )
    out += struct.pack(">b", cursor)
    removed = getattr(fight, "native_timeline_removed", None)
    if not isinstance(removed, list):
        raise ValueError("Missing authoritative native removal statuses")
    # aTS stage 0 moves the member to fem.sbE. Stage 2 consumes that
    # marker asynchronously, even after the turn ACK. Preserve it only
    # through the first live handoff (including a mid-turn coX), never in
    # either roster or fresh snapshots, which supply no callback identities.
    absent = excluded | hidden
    if pending_summon_animations:
        callbacks = (
            set(pending_summon_animations)
            & hidden
            & getattr(fight, "native_summon_retirements", {}).keys()
        ) - excluded
        # Presentation-only markers cannot exhaust the signed-byte count
        # needed by authoritative, reversible removals.
        available = 127 - sum(row["actor_id"] not in absent for row in removed)
        if len(callbacks) <= available:
            absent -= callbacks
    removed = [row for row in removed if row["actor_id"] not in absent]
    if len(removed) > 127:
        raise ValueError("Invalid projected native removal statuses")
    out += struct.pack(">b", len(removed))
    for row in removed:
        if row["modifications"]:
            raise ValueError("Unsupported native pending removed-turn modifications")
        out += struct.pack(
            ">qhih", row["actor_id"], row["progress"], row["position"], 0
        )
    # feN.rJ is bonus-point state. Native ac(-1) leaves its initial zero intact;
    # it must not be populated with Actor.turn_count.
    bonus_counts = {} if bonus_counts is None else bonus_counts
    out += struct.pack(">b", len(actors)) + b"".join(
        struct.pack(">qi", a.id, bonus_counts.get(a.id, 0)) for a in actors
    )
    return out


def recovery_packet(
    fight,
    body,
    *,
    deadline_ms,
    bonus_counts=None,
    excluded_actor_ids=(),
    new_turn=False,
    before_round_advance=False,
    pending_start_packets=(),
    pending_summon_animations=(),
):
    if len(body) != 4 or struct.unpack(">i", body)[0] != fight.id:
        raise ValueError("Recovery request belongs to another fight")
    state = timeline(
        fight,
        deadline_ms=deadline_ms,
        bonus_counts=bonus_counts,
        excluded_actor_ids=excluded_actor_ids,
        new_turn=new_turn,
        before_round_advance=before_round_advance,
        pending_start_packets=pending_start_packets,
        pending_summon_animations=pending_summon_animations,
    )
    # fg/fh field envelope: count1,(index0,absolute offset6), data marker0,
    # followed by fcc i16length+SU. cvn carries the complete fg envelope.
    envelope = struct.pack(">BBiBh", 1, 0, 6, 0, len(state)) + state
    if len(envelope) >= 32768:
        raise ValueError("Recovery state exceeds native short length")
    return 12053, struct.pack(">ih", fight.id, len(envelope)) + envelope
