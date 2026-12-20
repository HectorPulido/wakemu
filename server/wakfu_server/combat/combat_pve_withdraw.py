"""Prepare an individual PvE withdrawal without ending the shared encounter.

This module only prepares private/native messages and a detached candidate.
The registry must commit durable withdrawal and HP before adopting it. The
original runtime stays untouched if encoding, ownership or persistence fails.
"""

from copy import deepcopy
from dataclasses import dataclass
import struct

from . import combat_death


def flush_before_withdrawal(writer, fight_id):
    """Drain writes authenticated by this owner before retiring its membership.

    The worker needs the encounter lock to detach the pending state. Wait on
    the socket thread before entering the registry's withdrawal transaction.
    """
    if not writer.flush_fight(fight_id, timeout=10):
        raise ValueError("Combat is still saving. Please try leaving again.")


@dataclass(frozen=True)
class Withdrawal:
    fight: object
    runtime: object
    private_runtime: object
    private_packets: tuple
    public_packets: tuple
    initial_actor: object
    removed_actor_ids: tuple
    turn_changed: bool


def initial_actor_snapshot(actor):
    # The pre-withdrawal receipt must not follow a live listener back into
    # the fight while its actor is only partly reconstructed.
    from .combat_characteristic_link import ObservableCharacteristicStats

    stats = actor.effect_stats
    memo = {}
    if isinstance(stats, ObservableCharacteristicStats):
        memo[id(stats)] = deepcopy(dict(stats), memo)
    return deepcopy(actor, memo)


def _clone_runtime(runtime, fight):
    from .combat_native_action_ids import NativeDelivery

    # RuntimeMessages owns the copy policy for external callback authority.
    # Reuse it while binding the separate fight preview and normalizing sealed
    # pending deliveries, which cannot be reconstructed by generic deepcopy.
    memo = {id(runtime.fight): fight}
    if isinstance(runtime.pending, NativeDelivery):
        memo[id(runtime.pending)] = list(runtime.pending)
    clone = deepcopy(runtime, memo)
    if type(clone.pending) is not list:
        clone.pending = list(clone.pending)
    return clone


def live_owner_accounts(fight):
    """Count living primary players, grouping heroes by their account."""
    from .combat_terminal_metadata import registered_summon_actor_ids

    summons = registered_summon_actor_ids(fight)
    if any(
        actor.id not in summons
        and (
            getattr(actor, "native_summon_source", None) is not None
            or getattr(actor, "is_summon", False) is True
        )
        for actor in fight.actors.values()
    ):
        raise ValueError("PvE owner roster contains an unregistered native summon")
    return frozenset(
        actor.owner_id
        for actor in fight.actors.values()
        if actor.controlled
        and actor.id not in summons
        and actor.hp > 0
        and not getattr(actor, "pve_withdrawn", False)
    )


def has_other_live_owner(fight, session):
    """Validate the requester before choosing an individual or full exit."""
    from .combat_terminal_metadata import registered_summon_actor_ids

    summons = registered_summon_actor_ids(fight)
    actor = fight.actors.get(session.character_id)
    if (
        actor is None
        or not actor.controlled
        or actor.id in summons
        or actor.owner_id != session.account_id
        or getattr(actor, "pve_withdrawn", False)
    ):
        raise ValueError("Invalid PvE exit owner")
    other_live = live_owner_accounts(fight) - {session.account_id}
    return bool(other_live)


def plan(session, fight, runtime):
    """Remove one live owner's actors; keep surviving owners and NPCs active.

    A private normal cvF triggers that client's native12925 continuation. It
    must never enter the shared broadcast. The removed actor remains in the
    historical roster at zero HP for checkpoints, while health persistence
    reads the original fight before publishing the candidate.
    """
    actor = fight.actors.get(session.character_id)
    if (
        actor is None
        or not actor.controlled
        or actor.owner_id != session.account_id
        or fight.phase not in ("placement", "active")
        or (runtime is not None and getattr(runtime, "fight", None) is not fight)
    ):
        raise ValueError("Invalid PvE withdrawal owner or runtime")
    from .combat_terminal_metadata import registered_summon_actor_ids

    other_accounts = live_owner_accounts(fight) - {session.account_id}
    summons = registered_summon_actor_ids(fight)
    remaining = [
        member
        for member in fight.actors.values()
        if member.controlled
        and member.id not in summons
        and member.owner_id in other_accounts
        and member.hp > 0
        and not getattr(member, "pve_withdrawn", False)
    ]
    if not remaining:
        raise ValueError("Last PvE owner requires full abandonment")
    if any(member.team != actor.team for member in remaining):
        raise ValueError("Individual withdrawal only supports same-team PvE")
    if runtime is None:
        from .combat_abandon import placement_runtime

        runtime = placement_runtime(fight, runtime)
    candidate = deepcopy(fight)
    candidate_runtime = _clone_runtime(runtime, candidate)
    original_current = None if fight.current is None else fight.current.id
    from .combat_terminal_metadata import registered_summon_actor_ids

    summons = registered_summon_actor_ids(candidate)
    removed_set = {
        member.id
        for member in candidate.actors.values()
        if member.controlled
        and member.owner_id == session.account_id
        and member.id not in summons
    }
    # Native summons retain caster/controller identities, including recursive
    # summon chains. NPC owner IDs alone cannot establish summon ownership.
    while True:
        discovered = {
            member.id
            for member in candidate.actors.values()
            if getattr(member, "native_summon_source", {}).get("caster_id")
            in removed_set
        }
        if discovered <= removed_set:
            break
        removed_set.update(discovered)
    removed = tuple(
        member.id for member in candidate.actors.values() if member.id in removed_set
    )
    public = []
    from .combat_scene_outcome import active_scene_grants, cleanup_scene_grants

    if active_scene_grants(candidate, actor_ids=removed_set):
        factory = getattr(candidate_runtime, "expiration_runtime_factory", None)
        if not callable(factory):
            raise ValueError("Earned scene withdrawal requires its native runtime")
        with candidate.effect_resolution():
            cleanup_scene_grants(
                candidate,
                factory(action_id=candidate_runtime.action_id + 1),
                public,
                actor_ids=removed_set,
            )
    lesson = getattr(candidate, "rii_element_lesson_contract", None)
    if (
        isinstance(lesson, dict)
        and lesson.get("initialized") is True
        and lesson.get("owner") in removed_set
    ):
        from .rii_lesson_grants import remove as remove_element_grants

        remove_element_grants(
            candidate,
            lesson["owner"],
            lesson["grant_uids"],
            public,
            action_id=candidate_runtime.action_id + 1,
        )
        del candidate.rii_element_lesson_contract
    from .rii_lesson_grants import remove_distance_if_present

    if remove_distance_if_present(
        candidate,
        public,
        action_id=candidate_runtime.action_id + 1,
        owner_ids=removed_set,
    ):
        del candidate.rii_distance_lesson_contract
    from .rii_lesson_grants import remove_area_if_present

    if remove_area_if_present(
        candidate,
        public,
        action_id=candidate_runtime.action_id + 1,
        owner_ids=removed_set,
    ):
        del candidate.rii_area_lesson_contract
    from .rii_lesson_grants import remove_los_if_present

    if remove_los_if_present(
        candidate,
        public,
        action_id=candidate_runtime.action_id + 1,
        owner_ids=removed_set,
    ):
        del candidate.rii_los_lesson_contract
    from .rii_lesson_grants import remove_movement_if_present

    if remove_movement_if_present(
        candidate,
        public,
        action_id=candidate_runtime.action_id + 1,
        owner_ids=removed_set,
    ):
        del candidate.rii_movement_lesson_contract
    from .rii_lesson_grants import remove_states_if_present

    if remove_states_if_present(
        candidate,
        public,
        action_id=candidate_runtime.action_id + 1,
        owner_ids=removed_set,
    ):
        del candidate.rii_states_lesson_contract
    from .combat_encounter_scene_helpers import (
        helper_actor_ids_for_departing,
        retire_departing_scene_helpers,
    )

    if helper_actor_ids_for_departing(candidate, removed_set):
        factory = getattr(candidate_runtime, "expiration_runtime_factory", None)
        if not callable(factory):
            raise ValueError("Scene helper withdrawal requires its native runtime")
        retire_departing_scene_helpers(
            candidate,
            removed_set,
            factory(action_id=candidate_runtime.action_id + 1),
            public,
        )
    from .combat_summon_retirement import retired_summon_ids

    retired_summons = retired_summon_ids(candidate)
    # A surviving teammate can retain a native artifact whose original caster
    # leaves here. Capture its source facts before QI/PV retirement; active
    # authority remains unavailable after departure.
    from .combat_retained_departure_source import capture_departure_sources

    factory = getattr(candidate_runtime, "expiration_runtime_factory", None)
    if callable(factory):
        source_factory = factory(action_id=candidate_runtime.action_id + 1)
        capture_departure_sources(
            candidate,
            set(removed) - set(retired_summons),
            getattr(source_factory, "summon_authority", None),
        )
    for identity in removed:
        if identity in retired_summons:
            # Final descendants already released QI and captured availability.
            # Keep their verified OUT_OF_PLAY history instead of removing a
            # nonexistent slot or unregistering their retirement authority.
            continue
        target = candidate.actors[identity]
        from .combat_pve_departure import retire_pve_actor

        retire_pve_actor(
            candidate,
            target,
            root_actor_id=session.character_id,
            owner_id=session.account_id,
        )
        target.pve_withdrawn = True
        if target.hp > 0:
            from .combat_hp_raw import hp_raw_present, set_hp_raw_current

            if hp_raw_present(target):
                set_hp_raw_current(target, 0)
            else:
                target.hp = 0
            if target.effect_stats is not None:
                if (
                    not isinstance(target.effect_stats, dict)
                    or 1 not in target.effect_stats
                ):
                    raise ValueError(
                        "Missing withdrawn actor HP characteristic snapshot"
                    )
                if not hp_raw_present(target):
                    target.effect_stats[1] = 0
            candidate._event(
                "withdrawn", actor_id=identity, owner_id=session.account_id
            )
        # Withdrawal finalizes both living actors and existing reversible KO.
        public.extend(
            combat_death.death_messages(candidate_runtime, identity, fighter_state=2)
        )
    turn_changed = False
    if candidate.phase == "active":
        candidate._settle_deaths()
        turn_changed = original_current != candidate.current.id
        # A pending aUM animation barrier must be maintained by the registry:
        # only remove the withdrawing owner from its required ACK membership.
        # If no barrier is pending, deliver the new active actor immediately.
        if turn_changed and candidate_runtime.awaiting_ack is None:
            candidate_runtime.turn_deadline = candidate_runtime.deadline_turn = None
            public.extend(candidate_runtime.turn_started())
        elif turn_changed:
            # The successor packets refer to a different actor now. Rebuild
            # without exposing it before the remaining owners acknowledge.
            previous_ack = candidate_runtime.awaiting_ack
            candidate_runtime.awaiting_ack = None
            candidate_runtime.pending = list(
                candidate_runtime.turn_started(arm_deadline=False)
            )
            candidate_runtime.awaiting_ack = previous_ack

    # Death and successor packets form one public allocation boundary. Some
    # existing turn helpers return prepared deliveries; reassigning the whole
    # ordinary list once avoids collisions with preceding raw death events.
    public = tuple(candidate_runtime.prepare_delivery(public)) if public else ()
    private = _clone_runtime(candidate_runtime, deepcopy(candidate))
    private.fight.phase = "finished"
    private.fight.winner = None
    private.awaiting_ack = None
    private.pending = []
    private.turn_deadline = private.deadline_turn = None
    private.abandon_owner = (session.account_id, session.character_id)
    private.abandon_returned = False
    from .combat_terminal_metadata import registered_summon_actor_ids

    summon_ids = registered_summon_actor_ids(private.fight)
    for member in private.fight.actors.values():
        if member.id != session.character_id and member.id not in summon_ids:
            member.pve_withdrawn = True
    from .combat_pve_departure import retired_pve_actor_ids

    # Native retirement attests the withdrawn flag as well as QI/PV removal.
    # The private cleanup must retain that authority instead of reviving its
    # root solely to pass the ordinary singleton abandonment validator.
    if session.character_id in retired_pve_actor_ids(private.fight):
        private.pve_withdrawal_owner = (session.account_id, session.character_id)
    else:
        # Legacy domains without native topology retain their existing codec.
        private.fight.actors[session.character_id].pve_withdrawn = False
    losers = [session.character_id]
    from .combat_snapshot_actor_visibility import hidden_snapshot_actor_ids

    hidden = hidden_snapshot_actor_ids(fight)
    winners = [
        member.id
        for member in fight.actors.values()
        if member.team != actor.team and member.id not in hidden
    ]
    from .native_order_trial_encounter import empty_opposition_allowed

    if (not winners and not empty_opposition_allowed(fight)) or max(
        len(losers), len(winners)
    ) > 127:
        raise ValueError("Unsupported PvE withdrawal result layout")
    payload = private._prefix() + b"\x00"
    for identities in (losers, winners, []):
        payload += struct.pack(">b", len(identities)) + b"".join(
            struct.pack(">q", identity) for identity in identities
        )
    private_packets = tuple(
        private.prepare_delivery([(12238, payload), private._flush()])
    )
    return Withdrawal(
        candidate,
        candidate_runtime,
        private,
        private_packets,
        tuple(public),
        initial_actor_snapshot(actor),
        removed,
        turn_changed,
    )
