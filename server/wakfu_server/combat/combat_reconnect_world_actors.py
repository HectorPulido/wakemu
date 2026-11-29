"""Restore ordinary world objects before an owned combat bootstrap.

Exploration snapshots exclude claimed monster groups. A fresh client therefore
needs their native appearances before cvb can resolve combat participants.
This projection does not release the group or modify the shared fight.
"""


def ordinary_npc_appearances(fight, shared):
    if getattr(fight, "rift_wave_state", None) is not None:
        return ()  # Rift snapshots own their current wave appearances.
    context = shared.join_context
    if not isinstance(context, dict) or "monsters" not in context:
        return ()  # Friendly duels have no monster-group authority.
    monsters = context["monsters"]
    if not isinstance(monsters, dict):
        raise ValueError("Reconnect monster metadata must be an owned mapping")
    from .combat_snapshot_actor_visibility import hidden_snapshot_actor_ids

    hidden = hidden_snapshot_actor_ids(fight)
    registrations = getattr(fight, "native_summon_registrations", {})
    actors = [
        actor
        for actor in fight.actors.values()
        if not actor.controlled
        and actor.id not in registrations
        and actor.id not in hidden
    ]
    if {actor.id for actor in actors} - monsters.keys():
        raise ValueError("Reconnect is missing original NPC appearance authority")
    if not actors:
        return ()
    group_key = context.get("group_key")
    if (
        not isinstance(group_key, (tuple, list))
        or len(group_key) != 3
        or tuple(group_key[:2]) != (shared.map_id, shared.instance_id)
        or type(group_key[2]) is not int
        or not 0 < group_key[2] < 2**63
    ):
        raise ValueError("Reconnect lacks the claimed NPC group identity")
    from wakfu_server.monsters import owned_instance
    from .combat_encounter_roles import roles_from_record
    from .combat_encounter_scene_helpers import helper_initial_team
    from .combat_monster_world import spawn_group

    members = []
    roles = None
    for actor in actors:
        original = monsters[actor.id]
        if (
            original.get("id") != actor.id
            or original.get("map_id") != shared.map_id
            or original.get("instance_id") != shared.instance_id
        ):
            raise ValueError("Reconnect NPC identity differs from its owned group")
        if original.get("team") != actor.team:
            # The owned group keeps its source side. A frozen constructor can
            # assign the same NPC to a different encounter side.
            if roles is None:
                record = getattr(fight, "native_encounter_roles", None)
                if record is None:
                    raise ValueError(
                        "Reconnect NPC identity differs from its owned group"
                    )
                roles = roles_from_record(
                    record,
                    map_id=shared.map_id,
                    monster_references=[member["ref"] for member in monsters.values()],
                )
            helper_team = helper_initial_team(fight, actor.id)
            source_team = 0 if helper_team == roles.player_team else 1
            fight_team = roles.npc_team if helper_team is None else helper_team
            if (original.get("team"), actor.team) != (source_team, fight_team):
                raise ValueError("Reconnect NPC identity differs from its owned group")
        members.append(
            owned_instance(
                original["ref"],
                original["level"],
                actor.id,
                map_id=shared.map_id,
                instance_id=shared.instance_id,
                x=actor.position[0],
                y=actor.position[1],
                z=actor.position[2],
                team=actor.team,
            )
        )
    return ((12608, spawn_group(members, group_id=group_key[2])),)


def ordinary_player_appearances(
    fight, shared, session, *, character_source, serializer
):
    """Hydrate missing ordinary player identity before combat-only myE data.

    The selected character already owns its fresh world bootstrap. Other
    players and heroes need full world name/appearance/equipment, including
    reversible OFF_PLAY corpses. Native summons own their creation payloads.
    """
    from .combat_snapshot_actor_visibility import hidden_snapshot_actor_ids

    hidden = hidden_snapshot_actor_ids(fight)
    registrations = getattr(fight, "native_summon_registrations", {})
    from .combat_companions import registered_companion_ids

    companions = registered_companion_ids(fight)
    actors = [
        actor
        for actor in fight.actors.values()
        if actor.controlled
        and actor.id != session.character_id
        and actor.id not in registrations
        and actor.id not in companions
        and actor.id not in hidden
        and not getattr(actor, "pve_withdrawn", False)
    ]
    if not actors:
        return ()
    if not callable(character_source) or not callable(serializer):
        raise ValueError("Reconnect lacks full player appearance authority")
    packets = []
    for actor in actors:
        if type(actor.owner_id) is not int or actor.owner_id <= 0:
            raise ValueError("Reconnect ordinary player has no account owner")
        character = character_source(actor.owner_id, actor.id)
        if (
            not isinstance(character, dict)
            or character.get("id") != actor.id
            or character.get("account_id") != actor.owner_id
        ):
            raise ValueError("Reconnect player appearance source is foreign")
        packets.append(serializer(character))
    return tuple(packets)


def companion_appearances(fight):
    """Restore admitted native type5 identities without human character reads."""
    from .combat_companions import registered_companion_ids, world_spawn
    from .combat_snapshot_actor_visibility import hidden_snapshot_actor_ids

    identities = registered_companion_ids(fight)
    hidden = hidden_snapshot_actor_ids(fight)
    packets = []
    for identity in sorted(identities):
        actor = fight.actors[identity]
        if identity in hidden or getattr(actor, "pve_withdrawn", False):
            continue
        source = fight.native_companion_sources[str(identity)]
        packets.append(
            (
                12608,
                world_spawn(
                    dict(
                        source,
                        x=actor.position[0],
                        y=actor.position[1],
                        z=actor.position[2],
                    )
                ),
            )
        )
    return tuple(packets)
