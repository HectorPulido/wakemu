"""Publish reviewed round events to retained states of native encounter summons."""

# Native one-shot subscriptions install their successor during table delivery.
# Snapshotting the retained entries before replay leaves it for the next table.
_TOTEM_RECOVERY = (7303, frozenset((332405, 332406, 332407)))
_TABLE_STATES = {
    5115: (6175, frozenset((293082, 293102, 293429))),
    5359: _TOTEM_RECOVERY,
    5360: _TOTEM_RECOVERY,
}


def table_participants(fight):
    participants = []
    for identity, record in getattr(fight, "native_summon_registrations", {}).items():
        reference = record.get("authority", {}).get("native_npc_prototype_ref")
        if reference not in _TABLE_STATES:
            continue
        actor = fight.actors[identity]
        if actor.hp > 0:
            participants.append((actor, _TABLE_STATES[reference]))
    return participants


def table_deliveries(dispatcher, *, already_opened=()):
    fight = dispatcher.native_retention.fight
    result = []
    for actor, (state, roots) in table_participants(fight):
        if actor.id in already_opened:
            continue
        carriers = {
            item.uid
            for item in actor.state_ledger.entries
            if item.reference == state and item.caster_id == item.target_id == actor.id
        }
        if not carriers:
            continue
        retained = fight.native_owned_group_effects
        eligible = sorted(
            entry.uid
            for entry in dispatcher.native_retention.view().manager_entries(actor.id)
            if entry.generic_effect in roots
            and retained[entry.uid]["invocation"]["state_uid"] in carriers
        )
        if eligible:
            result.append(dict(actor_id=actor.id, eligible_uids=eligible))
    return result
