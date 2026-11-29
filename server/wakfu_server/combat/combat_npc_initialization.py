"""Ordinary fresh bje.aQc initial states from activated native descriptors.

Native evidence: big.a(eGH) consumes cle short triples after bje.c(blj),
with SELF caster, null PL, flag==0 rBq and unconditional rBr. This is a
constructor boundary, before controller/team/QI insertion, not a combat turn.
Finite clocks deliberately retain the existing unsupported-timeline rejection.
"""
from dataclasses import asdict, replace


SACRIFICES_VOYAGER_START = "wakemu.sacrifices-4830-voyager-start-v1"
_SACRIFICES_VOYAGER_ROUTE = "quest-npc-1304-2077-242-1902-12341"
_SACRIFICES_VOYAGER_NATIVE_TRIPLES = (6719, 1, 1, 6722, 1, 1)


def _sacrifices_voyager(fight, monsters):
    scene = getattr(fight, "native_encounter_scene", None)
    if scene is None or scene["descriptor"]["policy_id"] != SACRIFICES_VOYAGER_START:
        return None

    from .combat_encounter_scene_policy import frozen_scene

    frozen_scene(fight)
    scope = scene["scope"]
    if (
        (scope["route_key"], scope["map_id"], scope["room_order"])
        != (_SACRIFICES_VOYAGER_ROUTE, 1304, 1)
        or scope["instance_id"] <= 0
        or scope["group_id"] <= 0
        or scope["policy_version"] < 2
        or not scope["evidence_hashes"]
    ):
        raise ValueError("Sacrifices Voyager start requires its pinned owned room")
    bindings = scope["actor_bindings"]
    if len(bindings) != 1 or (bindings[0]["ref"], bindings[0]["descriptor_level"]) != (
        5252,
        1,
    ):
        raise ValueError("Sacrifices Voyager start requires the original actor")
    identity = bindings[0]["actor_id"]
    # Other constructor calls may supply only a newly joined actor or summon.
    if identity not in monsters:
        return None
    monster, actor = monsters[identity], fight.actors[identity]
    if (
        len(monsters) != 1
        or monster["id"] != identity
        or monster["ref"] != 5252
        or actor.controlled
        or actor.effective_level != 1
    ):
        raise ValueError("Sacrifices Voyager start requires the original actor")
    return identity


def native_fresh_ordinary_instance_authority(authority):
    """Actual fresh eGj constructor, before any POSITION/fE publication.

    eGj.aWs explicitly resets aJo to long zero; eKB reads that exact field
    through arM. This constructor value is not a missing-map fallback.
    Registered actors continue to use their independently published POSITION.
    """
    from .combat_runtime_adapter import NativeActorAuthority

    if (
        not isinstance(authority, NativeActorAuthority)
        or authority.is_player is not False
        or authority.native_in_play is not False
        or authority.native_instance_id is not None
        or authority.targeting.get("bcN") != -1
    ):
        raise ValueError("Missing fresh ordinary NPC constructor authority")
    return replace(authority, native_instance_id=0)


def initial_plans(fight, monsters):
    if not monsters:
        return {}
    from .combat_aguabrial_scene import peak_duel_initial_states
    from .combat_npc_attack import npc_spell_catalog
    from .combat_summon_initial_states import initial_state_plan

    voyager = _sacrifices_voyager(fight, monsters)
    policy = npc_spell_catalog().get("activation_policy")
    if policy is None:
        if voyager is not None:
            raise ValueError("Sacrifices Voyager native activation is absent")
        return {}
    if policy.get("schema") != "native-npc-activation-v1":
        raise ValueError("Invalid NPC initialization activation policy")
    result = {}
    for identity, monster in monsters.items():
        actor = fight.actors[identity]
        row = policy["enabled_monsters"].get(str(monster["ref"]))
        if row is None:
            if identity == voyager:
                raise ValueError("Sacrifices Voyager native activation is absent")
            continue
        if (
            not isinstance(row, dict)
            or type(row.get("min_level")) is not int
            or type(row.get("max_level")) is not int
            or not 1 <= row["min_level"] <= row["max_level"] <= 32767
        ):
            raise ValueError("Invalid NPC initialization source recommendations")
        if (
            type(actor.effective_level) is not int
            or not 1 <= actor.effective_level <= 32767
        ):
            raise ValueError("Invalid ordinary NPC constructor level")
        if identity == voyager and row.get("spell_ids") != [7150, 7151]:
            raise ValueError("Sacrifices Voyager native spell book changed")
        if row.get("spell_ids") == []:
            from .combat_npc_event_controller import event_controller_record

            if (
                event_controller_record(policy, monster["ref"], actor.effective_level)
                is None
            ):
                continue
        raw = row.get("initial_state_triples", [])
        raw = peak_duel_initial_states(fight, identity, monster["ref"], raw)
        if identity == voyager:
            if tuple(raw) != _SACRIFICES_VOYAGER_NATIVE_TRIPLES:
                raise ValueError("Sacrifices Voyager native starting states changed")
            raw = raw[3:]
        plan = initial_state_plan(raw, actor.effective_level)
        if plan:
            result[identity] = (monster["ref"], tuple(raw), plan)
    return result


def initial_property_counts(monsters):
    """Preflight native creation properties independently of state activation."""
    if not monsters:
        return {}
    from .combat_ordinary_authority import native_property_catalog
    from .combat_property_stack import add_property

    profiles = native_property_catalog()["npc"]
    result = {}
    for identity, monster in monsters.items():
        profile = profiles.get(str(monster["ref"]))
        if profile is None:
            raise ValueError("Missing native ordinary NPC creation properties")
        result[identity] = {}
        for kind in ("fight", "world"):
            counts = {}
            for prop in profile[kind + "_properties"]:
                add_property(counts, prop)
            result[identity][kind] = counts
    return result


def install_initial_properties(actor, properties):
    """Install fresh NPC constructor facts independently of innate states."""
    for kind in ("fight", "world"):
        counts = dict(properties[kind])
        setattr(actor, "native_" + kind + "_property_counts", counts)
        setattr(actor, "native_" + kind + "_properties", frozenset(counts))
    # Every fresh bje owns this status, including monsters with no innate
    # state plan. Walking and death predicates consume the constructor kind.
    # A later state-initialization pass must preserve an already assigned status.
    if not hasattr(actor, "native_death_status"):
        from .combat_native_death_status import initialize_fresh_bje_death_status

        initialize_fresh_bje_death_status(actor)


def constructor_stat_context(fight, invocation):
    """Authorize detached SELF constructors or the checked scene SELF publisher."""
    from .combat_summon_initialization import detached_actor
    from .combat_scene_controlled_states import placement_stat_context

    actor = detached_actor(fight, invocation.caster_id)
    return (
        actor is not None and invocation.target_id == actor.id
    ) or placement_stat_context(fight, invocation)


def constructor_cell_group_context(fight, effect, invocation):
    """Actual detached eZQ/PO cell groups also have no PN.bac() clock."""
    from .combat_effect_groups import NATIVE_CELL_GROUP_FAMILIES
    from .combat_summon_initialization import detached_actor

    return (
        detached_actor(fight, invocation.caster_id) is not None
        and invocation.target_id is None
        and getattr(invocation, "native_target_cell_argument", False) is True
        and type(effect.get("effect_class")) is int
        and effect["effect_class"] in NATIVE_CELL_GROUP_FAMILIES
        and effect.get("native_definition_class") == "eVy"
        and type(effect.get("native_execution_mode")) is int
        and effect["native_execution_mode"] == 2
    )


def _runtime(monsters, actor_id, *, characters=None):
    import random
    from .combat_server_spell import (
        OrdinaryActorAuthority,
        ordinary_cast_authority,
        NativeEffectTimingProvider,
        NativeServerRuntimeAdapter,
        NativeEffectRuntimeFactory,
        characteristic_registry,
        states_catalog,
    )
    from .combat_npc_attack import npc_runtime_catalog
    from .combat_random_group import RandomGroupAuthority
    from .combat_relative_probability import RelativeGroupAuthority
    from .combat_npc_spellbook import ordinary_npc_spellbook

    characters = {} if characters is None else dict(characters)
    actors = OrdinaryActorAuthority(
        characters=characters,
        monsters=monsters,
        decks={identity: frozenset() for identity in characters},
        excluded_decks={identity: frozenset() for identity in characters},
        npc_spellbook=ordinary_npc_spellbook,
    )
    from .combat_summon import RegisteredSummonAuthority

    actors = RegisteredSummonAuthority(actors)
    states = states_catalog()
    rng = random.Random()
    authority = ordinary_cast_authority(
        actors=actors,
        timing=NativeEffectTimingProvider(states),
        rng=rng,
        critical=False,
    )
    adapter = NativeServerRuntimeAdapter(
        actor_authority=actors,
        cast=authority,
        viewer_id=actor_id,
    )
    compiled = npc_runtime_catalog(imported=True)
    factory = NativeEffectRuntimeFactory(
        effects=compiled.source_effects,
        state_catalog=states,
        characteristic_registry=characteristic_registry(),
        compiled_effects=compiled,
        action_id=1,
        contexts=adapter.contexts(),
        displacement_authority=actors,
        summon_authority=actors,
        transaction_rng=rng,
    )
    factory.native_rail_movement_authority = actors
    factory.relative_group_children = RelativeGroupAuthority(
        effects=factory.effects,
        actor_authority=actors,
        condition_context=adapter.condition,
        draw_integer=lambda total: rng.randint(1, total),
        draw_fraction=lambda fraction: rng.random() < fraction,
    )
    factory.random_group_children = RandomGroupAuthority(
        effects=factory.effects,
        condition_context=adapter.condition,
        draw_integer=lambda total: rng.randrange(total),
    )
    return factory, actors


def initialize_ordinary_npcs(fight, monsters, plans):
    """Mutate only the caller-owned private constructor preview."""
    from .combat_summon_creation import native_fresh_summon_authority
    from .combat_summon_initialization import (
        detached_summon_scope,
        install_initial_states,
    )
    from .combat_native_death_status import initialize_fresh_bje_death_status
    from .combat_property_stack import add_property

    receipts = {}
    actor_order = tuple(fight.actors)
    for identity, (reference, raw, plan) in plans.items():
        actor = fight.actors[identity]
        factory, actors = _runtime(monsters, identity)
        from .combat_ordinary_authority import native_property_catalog

        profile = native_property_catalog()["npc"][str(reference)]
        for kind in ("fight", "world"):
            counts = {}
            for prop in profile[kind + "_properties"]:
                add_property(counts, prop)
            setattr(actor, "native_" + kind + "_property_counts", counts)
            setattr(actor, "native_" + kind + "_properties", frozenset(counts))
        if not hasattr(actor, "native_death_status"):
            initialize_fresh_bje_death_status(actor)
        authority = replace(
            native_fresh_ordinary_instance_authority(
                native_fresh_summon_authority(actor, reference)
            ),
            is_summon=False,
            summon_root_id=actor.id,
            targeting=dict(
                native_fresh_summon_authority(actor, reference).targeting,
                bEe=42 not in actor.native_fight_properties,
                UNTARGETTABLE_BY_OTHER=21 in actor.native_fight_properties,
            ),
        )
        from .combat_companions import registered_source

        if registered_source(fight, actor, monsters[identity]) is not None:
            authority = replace(
                authority,
                native_actor_type=5,
                is_challenger=True,
                native_account_id=monsters[identity]["account_id"],
                native_primary_character_id=monsters[identity]["owner_character_id"],
            )
        applications = []
        team = actor.team
        del fight.actors[identity]
        actor.team = -1
        try:
            with detached_summon_scope(fight, actor, authority):
                # The client bje constructor performs these same notifications.
                # Keep all authoritative state/effect writes, discard its outbox.
                install_initial_states(
                    fight,
                    actor,
                    plan,
                    runtime_factory=factory,
                    application_results=applications,
                )
                if len(applications) != len(plan) or any(
                    item["applied"] is not True for item in applications
                ):
                    raise ValueError("Native ordinary initial state was not applied")
        finally:
            actor.team = team
            fight.actors[identity] = actor
            from .combat_retained_collections import replace_collection

            replace_collection(
                fight, "actors", {key: fight.actors[key] for key in actor_order}
            )
        receipts[identity] = dict(
            ref=reference,
            descriptor_level=actor.effective_level,
            raw_triples=list(raw),
            resolved_states=[asdict(item) for item in plan],
            applications=applications,
            initialized=True,
        )
    from .combat_npc_table_start_events import freeze_initial_listeners

    for identity, receipt in receipts.items():
        receipt["table_start_listeners"] = freeze_initial_listeners(
            fight, fight.actors[identity], receipt["ref"], receipt
        )
    fight.native_npc_initialization_receipts = {
        **getattr(fight, "native_npc_initialization_receipts", {}),
        **receipts,
    }
