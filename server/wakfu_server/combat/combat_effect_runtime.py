"""Reusable native effect runtime factory for authoritative spell previews.

No default execution/targeting/stat snapshots are invented. Each provider
callback receives the same preview and plan, then the effect/invocation when
needed. Native UID allocation and the outbox stay on that preview; callers
commit and emit only after prepare_spell_transaction succeeds.
"""

from wakfu_server import native_catalog as protocol_catalog
from dataclasses import dataclass, replace
from .combat_effect_dispatch import (
    EffectDispatcher,
    EffectInvocation,
    UnsupportedEffectExecution,
)
from .combat_effect_resolver import NativeEffectResolver
from .combat_damage_handler import NativeDamageHandler
from .combat_healing_handler import NativeHealingHandler
from .combat_damage_healing import HEAL_ELEMENTS, DAMAGE_FAMILIES
from .combat_stat_handler import NativeStatHandler
from .combat_state_handler import NativeStateHandler
from .combat_level_group import runtime_group_level as native_actor_group_level
from .combat_state_level_group import runtime_child_level as native_state_group_level
from .combat_hp_level_group import runtime_group_level as native_hp_group_level
from .combat_characteristic_level_group import (
    runtime_group_level as native_characteristic_group_level,
)
from .combat_trigger_level_group import (
    runtime_group_level as native_trigger_group_level,
)
from .combat_cost_level_group import runtime_group_level as native_cost_group_level
from .combat_state_decurse import NativeStateDecurseHandler
from .combat_native_timing_context import NativeEffectTimingProvider
from .combat_native_area_metadata import merge_native_point_areas


def _deliver_scene_terminal(dispatcher, fight):
    """Observe sealed scene outcomes after the complete native effect root."""
    changed = False
    if getattr(fight, "native_spirit_scene_admission", None) is not None:
        from .combat_encounter_objective_spirit import deliver_spirit_early_defeat

        changed = deliver_spirit_early_defeat(dispatcher)
    from .combat_scene_ball_goals import settle_terminal

    return settle_terminal(fight) or changed


def _spirit_damage_recipient(fight, invocation, ancestry):
    """Retain the triggering totem for cancellation and transfer damage to its passenger."""
    if not invocation.native_explicit_target or ancestry[-2:] not in (
        (178264, 178276),
        (391376, 391378),
    ):
        return invocation
    from .combat_carrying import carrying_relations

    carrier = fight.actors.get(invocation.target_id)
    if carrier is None or not carrying_relations(fight, carrier)["is_carrying"]:
        return invocation
    return replace(invocation, target_id=carrier.native_carried_actor_id)


def _bind_handler_events(handlers, healing, bind):
    """Bind each shared lifecycle once, preserving first occurrence order."""
    seen = set()
    for handler in handlers.values():
        events = vars(handler).get("event_lifecycle")
        if events is not None and id(events) not in seen:
            seen.add(id(events))
            bind(events)
    events = healing.event_lifecycle
    if events is not None and id(events) not in seen:
        bind(events)


@dataclass(frozen=True)
class NativeRuntimeContexts:
    """Explicit authoritative callbacks; every callback receives preview/plan.

    actor_candidates/resolution/native_targets/cell_eligible/condition/damage/
    healing/stat/state receive (preview, plan, effect, invocation).
    probability receives (preview, plan, probability, invocation).
    group_cells receives (preview, plan, effect, invocation).
    rounding and uid_start receive (preview, plan).
    uid_start must verify the authoritative persisted next UID or explicitly
    migrate a known snapshot. Handlers validate their returned context types.
    """

    actor_candidates: object
    resolution: object
    native_targets: object
    cell_eligible: object
    condition: object
    probability: object
    group_cells: object
    damage: object
    healing: object
    stat: object
    state: object
    rounding: object
    uid_start: object
    healing_events: object = None
    damage_block: object = None
    area_affiliation: object = None  # Actual faV.j(PV) captured eHg.bcM.
    area_obstacle_register: object = None  # Actual shared QI QK registration.
    selected_surface: object = None
    state_spell_level: object = None  # Exact eWu eq spellbook lookup for count4/5.
    state_random: object = None  # Native UK.pT bounded transaction draw.


def _merge_effects(effects, state_catalog):
    merged = dict(effects)
    identity = (
        "effect_class",
        "parameters",
        "children",
        "variant",
        "minimum_level",
        "maximum_level",
        "criteria",
        "target_masks",
        "native_target_selector",
        "native_effect_flags",
        "native_localization_enabled",
    )
    for reference, effect in state_catalog["effects"].items():
        if reference in merged:
            if any(merged[reference].get(key) != effect.get(key) for key in identity):
                raise ValueError("Conflicting native spell/state effect definition")
        else:
            merged[reference] = effect
    return merged


class NativeEffectRuntimeFactory:
    """Factory(preview, plan) -> dispatcher/private packet list.

    Families are selected by native effect class/registry metadata, never
    spell IDs. Unsupported effect families keep the dispatcher's fail-closed
    behavior. Every factory call owns fresh handlers and a fresh outbox.
    """

    def __init__(
        self,
        *,
        effects,
        state_catalog,
        characteristic_registry,
        action_id,
        contexts,
        displacement_authority=None,
        relative_group_children=None,
        random_group_children=None,
        healing_event_authority=None,
        compiled_effects=None,
        summon_authority=None,
        transaction_rng=None
    ):
        if type(action_id) is not int or not 0 < action_id < (1 << 31):
            raise ValueError("Invalid native effect action ID")
        if not isinstance(contexts, NativeRuntimeContexts) or any(
            not callable(value)
            for name, value in vars(contexts).items()
            if name
            not in (
                "healing_events",
                "damage_block",
                "area_affiliation",
                "area_obstacle_register",
                "selected_surface",
                "state_spell_level",
                "state_random",
            )
        ):
            raise ValueError("Missing authoritative native runtime context provider")
        if contexts.selected_surface is not None and not callable(
            contexts.selected_surface
        ):
            raise ValueError("Native selected surface provider must be callable")
        if contexts.state_spell_level is not None and not callable(
            contexts.state_spell_level
        ):
            raise ValueError("Native state spell-level provider must be callable")
        if contexts.state_random is not None and not callable(contexts.state_random):
            raise ValueError("Native state random provider must be callable")
        if contexts.healing_events is not None and not callable(
            contexts.healing_events
        ):
            raise ValueError("Native lifecycle event provider must be callable")
        if contexts.damage_block is not None and not callable(contexts.damage_block):
            raise ValueError("Native block RNG callback must be callable")
        if contexts.area_affiliation is not None and not callable(
            contexts.area_affiliation
        ):
            raise ValueError("Native area affiliation callback must be callable")
        if contexts.area_obstacle_register is not None and not callable(
            contexts.area_obstacle_register
        ):
            raise ValueError(
                "Native area obstacle registration callback must be callable"
            )
        if compiled_effects is None:
            self.effects = merge_native_point_areas(
                _merge_effects(effects, state_catalog)
            )
        else:
            from .combat_static_catalogs import CompiledEffects

            if (
                not isinstance(compiled_effects, CompiledEffects)
                or compiled_effects.source_effects is not effects
                or compiled_effects.source_states is not state_catalog
            ):
                raise ValueError("Compiled native catalog source identity mismatch")
            self.effects = compiled_effects.effects
        self.state_catalog = state_catalog
        self.characteristic_registry = characteristic_registry
        self.action_id = action_id
        self.contexts = contexts
        self.displacement_authority = displacement_authority
        self.relative_group_children = relative_group_children
        self.random_group_children = random_group_children
        self.summon_authority = summon_authority
        self.healing_event_authority = healing_event_authority
        from random import Random

        if transaction_rng is not None and not isinstance(transaction_rng, Random):
            raise ValueError("Unknown authoritative transaction RNG owner")
        self.transaction_rng = transaction_rng

    def equipment_operation_capability(self):
        """Return side-effect-free routes/context for pre-pin graph assessment.

        This manifest mirrors the handler registration performed below. The
        eventual dispatcher still owns and validates the real instances; the
        manifest is only used before pinning, when constructing a dispatcher
        would mutate a private preview and advance its UID watermark.
        """
        from .combat_equipment_operation_capability import (
            FactoryOperationRoute,
            FactoryOperationRoutes,
            NativeFactoryEquipmentCapability,
        )
        from .combat_operation_registry import operation_for_family
        from .combat_set_current_characteristic import FAMILIES as SET_CURRENT_FAMILIES
        from .combat_maximum_resource import (
            FAMILIES as MAXIMUM_FAMILIES,
            NativeMaximumReductionHandler,
            NativeMaximumResourceHandler,
            REDUCTION_FAMILIES,
        )
        from .combat_state_handler import NativeStateHandler
        from .combat_stat_handler import NativeStatHandler
        from .combat_effect_dispatch import EffectDispatcher
        from .combat_state_decurse import NativeStateDecurseHandler
        from .combat_dispel import NativeDispelHandler
        from .combat_healing_handler import NativeHealingHandler
        from .combat_fight_property import NativeFightPropertyHandler
        from .combat_trigger_value_handler import NativeTriggerValueHandler
        from .combat_world_property_handler import NativeWorldPropertyHandler
        from .combat_final_modifier import NativeFinalModifierHandler
        from .combat_morph_handler import NativeMorphHandler
        from .combat_resource_loss_handler import NativeResourceLossHandler
        from .combat_orientation_effect import NativeOrientationHandler
        from .combat_armor import NativeArmorHandler
        from .combat_summon_handler import NativeSummonHandler
        from .combat_displacement import (
            NativeDisplacementHandler,
            FAMILIES as DISPLACEMENT_FAMILIES,
        )
        from .combat_carry_handler import NativeCarryHandler
        from .combat_maximum_resource import NativePercentageHPHandler
        from .combat_set_current_characteristic import (
            NativeSetCurrentCharacteristicHandler,
        )

        handlers = {
            **{family: NativeMaximumResourceHandler for family in MAXIMUM_FAMILIES},
            **{family: NativeMaximumReductionHandler for family in REDUCTION_FAMILIES},
            304: NativeStateHandler,
            # These handlers are installed by the real executor. Their generic
            # owned-graph capability still requires the operation-specific
            # retained/event/actor contexts before admission.
            25: NativeHealingHandler,
            321: NativeStateDecurseHandler,
            # 421 is installed when a retained container is present; generic
            # owned equipment graphs always carry that container.
            421: NativeDispelHandler,
            447: NativeFightPropertyHandler,
            # eZL's mutation is applied only against the actual scoped Qe.
            # Its capability additionally requires that owned state/event
            # replay retains that authoritative source scope.
            430: NativeTriggerValueHandler,
            # eYg class330 executes in EffectDispatcher._execute rather than
            # the handler map. This typed route is validated separately at
            # initialization and requires its group callbacks/context.
            330: EffectDispatcher,
            912: EffectDispatcher,
            999: EffectDispatcher,
            1020: EffectDispatcher,
            844: EffectDispatcher,
            913: EffectDispatcher,
            1047: EffectDispatcher,
            449: NativeWorldPropertyHandler,
            1093: NativeFinalModifierHandler,
            933: NativeMorphHandler,
            1: NativeDamageHandler,
            48: NativeResourceLossHandler,
            55: NativeResourceLossHandler,
            303: NativeOrientationHandler,
            986: NativePercentageHPHandler,
        }
        # __call__ installs this same handler for every native damage family.
        # The pre-pin manifest must describe those actual routes as well;
        # elemental event capability must not guess them from family1 alone.
        handlers.update({family: NativeDamageHandler for family in DAMAGE_FAMILIES})
        handlers.update({family: NativeHealingHandler for family in HEAL_ELEMENTS})
        handlers.update(
            {
                family: NativeSetCurrentCharacteristicHandler
                for family in SET_CURRENT_FAMILIES
            }
        )
        if self.displacement_authority is not None:
            handlers[1013] = NativeArmorHandler
            handlers.update(
                {family: NativeDisplacementHandler for family in DISPLACEMENT_FAMILIES}
            )
        if self.summon_authority is not None:
            handlers[307] = NativeSummonHandler
        # The actual executor always constructs these runners; their live
        # operations still require the retained context and carry authority.
        handlers.update({333: NativeCarryHandler, 334: NativeCarryHandler})
        rows = self.characteristic_registry.get("effects", self.characteristic_registry)
        if isinstance(rows, dict):
            for raw_family, row in rows.items():
                try:
                    family = int(raw_family)
                except (TypeError, ValueError):
                    continue
                if family in SET_CURRENT_FAMILIES:
                    continue
                if isinstance(row, dict) and row.get("runner") in ("eWQ", "eWR", "eXE"):
                    handlers[family] = NativeStatHandler

        routes = {}
        for family, handler_type in handlers.items():
            contract = operation_for_family(
                family,
                characteristic_registry=self.characteristic_registry,
                set_current_families=SET_CURRENT_FAMILIES,
            )
            if contract is None:
                continue
            routes[family] = FactoryOperationRoute(
                family,
                contract,
                handler_type,
                self,
                inline=(family in (330, 844, 912, 913, 999, 1020, 1047)),
            )
        manifest = FactoryOperationRoutes.create(self, routes)
        return manifest, NativeFactoryEquipmentCapability(self, manifest)

    def __call__(self, preview, plan):
        from .combat_runtime_backrefs import (
            FactoryOwnerReference,
            FactoryMethod,
            FactoryCallback,
        )
        from .combat_battleground_border import ensure_battleground_border

        ensure_battleground_border(preview)
        from .combat_environment_glyphs import ensure_environment_glyphs

        ensure_environment_glyphs(preview)
        rail_authority = getattr(self, "native_rail_movement_authority", None)
        if rail_authority is not None:
            if not callable(rail_authority):
                raise ValueError("Native rail movement authority must be callable")
            preview.native_rail_movement_authority = rail_authority
        provider = self.contexts
        next_uid = provider.uid_start(preview, plan)
        if type(next_uid) is not int or not 0 < next_uid < (1 << 63):
            raise ValueError("Missing valid authoritative running-effect UID start")
        if not hasattr(preview, "native_effect_uid_next"):
            raise ValueError(
                "Fight snapshot is missing persisted native effect UID counter"
            )
        persisted = preview.native_effect_uid_next
        if persisted is not None and (
            type(persisted) is not int
            or not 0 < persisted < (1 << 63)
            or next_uid < persisted
        ):
            raise ValueError(
                "Native effect UID start would reuse an allocated identity"
            )
        owned = (
            set(preview.owned_stat_effects)
            | set(preview.state_wire_payloads)
            | set(preview.native_owned_group_effects)
            | set(getattr(preview, "native_owned_spatial_effects", {}))
        )
        owned.update(
            entry.uid
            for actor in preview.actors.values()
            for entry in actor.state_ledger.entries
        )
        if owned and next_uid <= max(owned):
            raise ValueError("Native effect UID start conflicts with owned effects")
        preview.native_effect_uid_next = next_uid
        packets = []
        allocate = preview.allocate_effect_uid
        dispel = None
        state_cleanup = None
        container_cleanup = {}
        order_hooks = None
        retention = None
        if (
            plan.get("spell_id") is not None
            or plan.get("native_retained_container") is not None
        ):
            from .combat_retained_runtime import NativeRetainedRuntime

            retention = NativeRetainedRuntime(
                preview,
                packets,
                plan=plan,
                state_catalog=self.state_catalog,
                action_id=self.action_id,
                timing=NativeEffectTimingProvider(self.state_catalog),
            )
        else:
            preview.native_retained_tracking = (
                False  # Container-less legacy adapters cannot prove coverage.
            )

        def contextual(name):
            return lambda effect, invocation: getattr(provider, name)(
                preview, plan, effect, invocation
            )

        from .combat_effect_area_targets import (
            area_targets,
            area_target_context,
        )
        from .combat_ombrage_fusion import (
            fusion_candidates,
            permits_fusion_population,
        )

        def candidates(dispatcher, effect, invocation):
            from .combat_native_actor_lookup import native_actor

            actors = tuple(
                actor
                for actor in provider.actor_candidates(
                    preview, plan, effect, invocation
                )
                if not getattr(actor, "pve_withdrawn", False)
            )
            if any(native_actor(preview, actor.id) is not actor for actor in actors):
                raise ValueError(
                    "Target candidates must belong to the same authoritative preview"
                )
            if permits_fusion_population(dispatcher, plan, effect, invocation):
                return fusion_candidates(actors, invocation.caster_id)
            return actors + area_targets(preview)

        def target_contexts(effect, invocation):
            from .combat_effect_area_targets import retained_area_source_target

            contexts = provider.native_targets(preview, plan, effect, invocation)
            source = retained_area_source_target(preview, invocation.caster_id)
            if source is not None:
                contexts = {**contexts, source.id: area_target_context(source)}
            return {
                **contexts,
                **{
                    area.id: area_target_context(area) for area in area_targets(preview)
                },
            }

        def target_position(identity):
            from .combat_native_actor_lookup import native_actor

            actor = native_actor(preview, identity)
            if actor is not None:
                return actor.position
            from .combat_state_managers import registered_area_pv

            area = registered_area_pv(preview, identity)
            if area is not None:
                return area.position
            raise ValueError("Missing authoritative native target position")

        def resolution(effect, invocation):
            context = provider.resolution(preview, plan, effect, invocation)
            if retention is not None and retention.is_subscription(effect, invocation):
                if context.delivery != "immediate":
                    raise UnsupportedEffectExecution(
                        "Native subscription event replay requires an explicit activation context"
                    )
                return replace(context, delivery="registration")
            return context

        from .combat_direct_target import native_direct_target_policies
        from .combat_native_actor_lookup import native_actor

        def source_pv(effect, invocation):
            actor = native_actor(preview, invocation.caster_id)
            if actor is not None:
                return actor
            source = next(
                (
                    area
                    for area in area_targets(preview)
                    if area.id == invocation.caster_id
                ),
                None,
            )
            if source is not None:
                return source
            from .combat_effect_area_targets import retained_area_source_target

            return retained_area_source_target(preview, invocation.caster_id)

        from .combat_target_health_ordering import health_operand_for_pv
        from .combat_encounter_group_selection import permits_fresh_group_population
        from .combat_encounter_event_population import permits_event_group_population
        from .combat_encounter_recipient_binding import permits_native_recipient_binding
        from .combat_ogrest_phase_controller import (
            permits_turquoise_exit_population,
            permits_turquoise_inversion_population,
        )
        from .combat_ombrage_sun import permits_sun_end_population
        from .combat_external_turn_recipient import permits_owned_swap_population
        from .combat_sanctuary_exposure import permits_sanctuary_shell_population

        def fresh_group_population(dispatcher, effect, invocation):
            return (
                permits_fresh_group_population(preview, effect, invocation)
                or permits_event_group_population(preview, effect, invocation)
                or permits_turquoise_inversion_population(
                    dispatcher, effect, invocation
                )
                or permits_turquoise_exit_population(dispatcher, effect, invocation)
                or permits_fusion_population(dispatcher, plan, effect, invocation)
                or permits_sun_end_population(dispatcher, effect, invocation)
                or permits_owned_swap_population(dispatcher, effect, invocation)
                or permits_sanctuary_shell_population(dispatcher, effect, invocation)
            )

        native_resolver = NativeEffectResolver(
            actors=None,
            native_context=target_contexts,
            context=resolution,
            cell_eligible=contextual("cell_eligible"),
            caster=source_pv,
            direct_target_policies=native_direct_target_policies(),
            health_operand=lambda target: health_operand_for_pv(preview, target),
            preserve_explicit_recipient=lambda effect, invocation: permits_native_recipient_binding(
                preview, effect, invocation
            ),
        )

        def resolver(dispatcher, native_resolver, effect, invocation):
            if invocation.reference in (178276, 391378):
                invocation = _spirit_damage_recipient(
                    preview, invocation, dispatcher._active_ancestors
                )
            if retention is not None and retention.is_subscription(effect, invocation):
                effect = dict(effect, _native_group_registration_verified=True)
            if effect.get("effect_class") == 330 and (
                getattr(preview, "native_encounter_area_seed_policy", None) is not None
                or getattr(preview, "native_encounter_area_callback_programs", None)
                is not None
            ):
                from .combat_encounter_area_seed_source import (
                    resolve_seed_program_selection,
                )
                from .combat_effect_area import native_effect_areas

                return resolve_seed_program_selection(
                    native_resolver,
                    preview,
                    effect,
                    invocation,
                    effects=self.effects,
                    definitions=native_effect_areas(),
                )
            return native_resolver(effect, invocation)

        rng = lambda: provider.rounding(preview, plan)
        damage = NativeDamageHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("damage"),
            rng=rng,
            block_after_calculation=(
                contextual("damage_block")
                if provider.damage_block is not None
                else None
            ),
        )
        if getattr(preview, "rii_los_lesson_contract", None) is not None:
            # The training predicate reuses the same native actor authority as
            # the spell/casting resolver for a server-owned LOS recheck.
            damage.rii_los_actor_authority = self.summon_authority
            damage.rii_los_spell_id = plan.get("spell_id")
        damage.retention = retention
        from .combat_random_earth_damage import (
            NativeRandomEarthDamageHandler,
            initialized_handler_type,
            dispatcher_child_gate,
            ordinary_child_eligibility,
        )

        initialized_damage = initialized_handler_type(NativeDamageHandler)

        def initialized_child(source):
            return initialized_damage(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=lambda: source.uid,
                context=contextual("damage"),
                rng=rng,
                block_after_calculation=(
                    contextual("damage_block")
                    if provider.damage_block is not None
                    else None
                ),
            )

        random_earth = NativeRandomEarthDamageHandler(
            fight=preview,
            allocate_uid=allocate,
            rng=rng,
            actor_authority=self.summon_authority,
            child_factory=initialized_child,
            parent_context=contextual("stat"),
            child_execution_gate=lambda source, invocation: (_ for _ in ()).throw(
                ValueError(
                    "Native random damage requires initialized runtime lifecycle"
                )
            ),
        )
        healing = NativeHealingHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("healing"),
            rng=rng,
        )
        healing.retention = retention

        from .combat_target_property_eligibility import (
            target_property_eligibility,
            special_state_container,
        )

        if self.summon_authority is not None:
            target_eligibility = target_property_eligibility(
                fight=preview,
                actor_authority=self.summon_authority,
                retention=retention,
            )
            damage.target_eligibility = target_eligibility
            healing.target_eligibility = target_eligibility

        def undead_damage(
            healing, damage, actor_authority, effect, invocation, amount, runner
        ):
            from .combat_undead_healing import apply_undead_healing

            return apply_undead_healing(
                healing,
                damage,
                effect,
                invocation,
                amount,
                runner,
                actor_authority=actor_authority,
            )

        healing.undead_damage = FactoryCallback(
            undead_damage,
            FactoryOwnerReference(healing),
            FactoryOwnerReference(damage),
            self.summon_authority,
        )

        stat = NativeStatHandler(
            preview,
            packets,
            self.characteristic_registry,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        from .combat_resource_fill import (
            NativeResourceFillHandler,
            FAMILIES as RESOURCE_FILL_FAMILIES,
        )

        resource_fill = NativeResourceFillHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        from .combat_resource_loss_handler import NativeResourceLossHandler

        def loss_properties(actor):
            authority = self.summon_authority
            if authority is None or not callable(
                getattr(authority, "properties", None)
            ):
                raise ValueError("Native eVZ requires exact actor creation authority")
            return frozenset(authority.properties(preview, actor))

        loss = NativeResourceLossHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            properties=loss_properties,
            secondary_state=None,
        )
        collision_loss = None
        collision_executor = None
        if retention is not None:
            retention.stat_handler = stat
        from .combat_versioned_handlers import NativeVersionedHandlers

        # This private native handler table is fully assembled by this factory
        # before admission/replay begins. The same mapping object is captured by
        # dispatcher closures below, so runtime updates remain visible and
        # increment the version observed by structural replay qualification.
        handlers = NativeVersionedHandlers(
            {effect_class: damage for effect_class in DAMAGE_FAMILIES}
        )
        handlers.update({48: loss, 55: loss})
        handlers.update({family: resource_fill for family in RESOURCE_FILL_FAMILIES})
        handlers[635] = random_earth
        handlers[636] = random_earth
        from .combat_spell_cost_effect import NativeSpellCostHandler

        handlers[1065] = NativeSpellCostHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )
        handlers[1066] = handlers[1065]
        from .combat_consume_resources import NativeConsumeResourcesHandler

        consume_resources = NativeConsumeResourcesHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )
        handlers[923] = consume_resources
        from .combat_maximum_resource import (
            NativeMaximumResourceHandler,
            NativeMaximumReductionHandler,
            NativePercentageHPHandler,
        )

        maximum = NativeMaximumResourceHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers.update({kind: maximum for kind in (20, 31, 41, 191, 991)})
        from .combat_characteristic_link import (
            NativeCharacteristicLinkHandler,
            bind_characteristic_stats,
        )

        if getattr(preview, "native_characteristic_links", {}):
            bind_characteristic_stats(preview)
        handlers[1038] = NativeCharacteristicLinkHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )
        from .combat_death_script import NativeDeathScriptHandler

        death_script = NativeDeathScriptHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[1099] = death_script
        from .combat_disabled_spell_level import NativeDisabledSpellLevelHandler

        disabled_spell_level = NativeDisabledSpellLevelHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[47] = disabled_spell_level
        from .combat_kill import NativeKillHandler
        from .combat_summon_recall import NativeSummonRecallHandler
        from .combat_set_current_characteristic import (
            NativeSetCurrentCharacteristicHandler,
            FAMILIES as SET_CURRENT_FAMILIES,
        )

        kill = NativeKillHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[28] = kill
        from .combat_hp_minimum_set import NativeHPMinimumSetHandler

        hp_minimum_set = NativeHPMinimumSetHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[830] = hp_minimum_set
        from .combat_caster_hp_maximum import NativeCasterHPMaximumHandler

        caster_hp_maximum = NativeCasterHPMaximumHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[250] = caster_hp_maximum
        summon_recall = NativeSummonRecallHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.summon_authority,
            actor_authority=self.summon_authority,
        )
        handlers[859] = summon_recall
        from .combat_protected_kill import NativeProtectedKillHandler

        protected_kill = NativeProtectedKillHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[332] = protected_kill
        from .combat_current_hp_restore import NativeCurrentHPRestoreHandler

        current_hp_restore = NativeCurrentHPRestoreHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[196] = current_hp_restore
        from .combat_affiliation_effect import NativeAffiliationHandler

        affiliation = NativeAffiliationHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[1030] = affiliation
        from .combat_ap_as_mp import NativeAPAsMPHandler

        ap_as_mp = NativeAPAsMPHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[808] = ap_as_mp
        set_current = NativeSetCurrentCharacteristicHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers.update({kind: set_current for kind in SET_CURRENT_FAMILIES})
        reduction = NativeMaximumReductionHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            probability=lambda chance, invocation: provider.probability(
                preview, plan, chance, invocation
            ),
        )
        handlers.update({kind: reduction for kind in (56, 57, 192)})
        from .combat_hp_maximum_reduction import NativeHPMaximumReductionHandler

        hp_maximum_reduction = NativeHPMaximumReductionHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            probability=lambda chance, invocation: provider.probability(
                preview, plan, chance, invocation
            ),
        )
        handlers[21] = hp_maximum_reduction
        from .combat_minimum_resource import NativeMinimumResourceHandler

        minimum_resource = NativeMinimumResourceHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )
        handlers.update({kind: minimum_resource for kind in (877, 1003)})
        from .combat_characteristic_swap_handler import NativeCharacteristicSwapHandler

        characteristic_swap = NativeCharacteristicSwapHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[1049] = characteristic_swap
        from .combat_characteristic_transfer_handler import (
            NativeCharacteristicTransferHandler,
        )

        characteristic_transfer = NativeCharacteristicTransferHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[1070] = characteristic_transfer
        from .combat_world_property_handler import NativeWorldPropertyHandler

        world_property = NativeWorldPropertyHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            authority=self.displacement_authority,
            rng=rng,
        )
        handlers[449] = world_property
        from .combat_effect_profession import (
            NativeProfessionHandler,
            FAMILIES as PROFESSION_FAMILIES,
        )

        profession = NativeProfessionHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            authority=self.displacement_authority,
            rng=rng,
        )
        handlers.update({family: profession for family in PROFESSION_FAMILIES})
        from .combat_cell_null import NativeCellNullHandler

        if self.summon_authority is not None:
            from .combat_summon_handler import NativeSummonHandler

            if retention is None:
                raise ValueError("Native summons require owned container authority")
            summon = NativeSummonHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                actor_authority=self.summon_authority,
                container_level=retention.container_level,
                container=retention.container,
                rng=rng,
            )
            summon.retained_application = retention.register_applied_summon
            handlers[307] = summon
            from .combat_captured_summon_handler import NativeCapturedSummonHandler

            captured_summon = NativeCapturedSummonHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                actor_authority=self.summon_authority,
                container_level=retention.container_level,
                container=retention.container,
                rng=rng,
            )
            handlers[324] = captured_summon
            from .combat_character_copy_handler import NativeCharacterCopyHandler
            from .combat_native_spell_casting import catalog as casting_catalog

            character_copy = NativeCharacterCopyHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                actor_authority=self.summon_authority,
                container_level=retention.container_level,
                container=retention.container,
                rng=rng,
                casting_definitions=casting_catalog,
            )
            handlers[1002] = character_copy
            from .combat_target_copy_handler import NativeTargetCopyHandler

            target_copy = NativeTargetCopyHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                actor_authority=self.summon_authority,
                container_level=retention.container_level,
                container=retention.container,
                rng=rng,
                casting_definitions=casting_catalog,
                source_effects=self.effects,
            )
            handlers[994] = target_copy
            from .combat_three_spell_copy_handler import NativeThreeSpellCopyHandler

            three_spell_copy = NativeThreeSpellCopyHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                actor_authority=self.summon_authority,
                container_level=retention.container_level,
                container=retention.container,
                rng=rng,
                casting_definitions=casting_catalog,
                source_effects=self.effects,
            )
            handlers[839] = three_spell_copy
            from .combat_summon_initialization import summon_initializer

            summon.builder.initialize_states = summon_initializer(self, packets)
            from .combat_encounter_registered_programs import (
                registered_program_initializer,
            )

            summon.initialize_registered_gameplay = registered_program_initializer(
                self, packets
            )
            captured_summon.builder.initialize_states = summon_initializer(
                self, packets
            )
            character_copy.builder.initialize_states = summon_initializer(self, packets)
            target_copy.builder.initialize_states = summon_initializer(self, packets)
            three_spell_copy.builder.initialize_states = summon_initializer(
                self, packets
            )
            from .combat_copied_equipment_execution import equipment_initializer

            summon.initialize_equipment = equipment_initializer(self)
            character_copy.initialize_equipment = equipment_initializer(self)
        if retention is not None:
            from .combat_effect_area import NativeEffectAreaHandler

            from .combat_aura_removal import NativeAuraRemovalHandler

            aura_removal = NativeAuraRemovalHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                retention=retention,
                rng=rng,
            )
            handlers[316] = aura_removal
            from .combat_forced_retirement_handler import NativeForcedRetirementHandler

            forced_retirement = NativeForcedRetirementHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                retention=retention,
                rng=rng,
                actor_authority=self.summon_authority,
            )
            handlers[934] = forced_retirement
            from .combat_pointer_qi_handler import (
                NativeSpatialHandler,
                publish_spatial_registry,
            )

            spatial_qi = NativeSpatialHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                retention=retention,
                rng=rng,
                publish_registry=publish_spatial_registry,
            )
            handlers[937] = spatial_qi

            area_handler = NativeEffectAreaHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                container=retention.container,
                actor_authority=self.displacement_authority,
                area_affiliation=self.contexts.area_affiliation,
                area_obstacle_register=self.contexts.area_obstacle_register,
                fake_fighter_hp_enabled=True,
                fake_fighter_zero_copy_enabled=True,
                allocate_area_uid=preview.allocate_area_uid,
            )
            handlers[314] = area_handler
            handlers[308] = area_handler
            from .combat_target_aura import NativeTargetAuraHandler

            target_aura = NativeTargetAuraHandler(area_handler, retention, rng=rng)
            area_handler.target_aura_construction = FactoryMethod(
                target_aura.constructor
            )
            handlers[338] = target_aura
            handlers[315] = area_handler
            handlers[339] = area_handler
            handlers[813] = area_handler
            if self.displacement_authority is not None:
                handlers[1008] = area_handler
            from .combat_area_remove import NativeAreaRemovalHandler

            area_removal = NativeAreaRemovalHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                container=retention.container,
                rng=rng,
            )
            handlers[843] = area_removal
            handlers[911] = area_removal
            handlers[1021] = area_removal
            handlers[909] = area_removal
            from .combat_area_remove_reference import NativeAreaReferenceRemovalHandler

            area_reference_removal = NativeAreaReferenceRemovalHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                container=retention.container,
            )
            handlers[935] = area_reference_removal
        handlers[402] = NativeCellNullHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )
        from .combat_spell_grant import NativeSpellGrantHandler
        from .combat_area_property import NativeAreaPropertyHandler

        area_property = NativeAreaPropertyHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[451] = area_property

        handlers[649] = NativeSpellGrantHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )
        from .combat_parameter_maximum import NativeParameterMaximumHandler

        parameter_maximum = NativeParameterMaximumHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )
        handlers.update({kind: parameter_maximum for kind in (1201, 1202)})
        handlers[986] = NativePercentageHPHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )
        handlers.update({effect_class: healing for effect_class in HEAL_ELEMENTS})
        from .combat_orientation_effect import NativeOrientationHandler

        def orientation_roll(effect, invocation):
            condition = provider.condition(preview, plan, effect, invocation)
            query = condition.random_number_query
            if not callable(query):
                raise ValueError("Missing transaction-owned native orientation RNG")
            return query(4, ()) + 1

        handlers[303] = NativeOrientationHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            authority=self.displacement_authority,
            draw_mode=orientation_roll,
        )
        from .combat_force_characteristic import NativeForcedCharacteristicHandler
        from .combat_copy_characteristic import NativeCopyCharacteristicHandler

        handlers[1001] = NativeCopyCharacteristicHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        forced = NativeForcedCharacteristicHandler(
            preview,
            packets,
            self.characteristic_registry,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        for reference, row in self.characteristic_registry["effects"].items():
            if row["runner"] not in ("eWQ", "eWR", "eXE", "eYO"):
                raise ValueError("Unsupported native characteristic registry family")
            identity = int(reference)
            if identity in handlers or identity == 304:
                raise ValueError(
                    "Native characteristic registry conflicts with effect family"
                )
            handlers[identity] = forced if row["runner"] == "eYO" else stat
        if self.displacement_authority is not None:
            from .combat_displacement import NativeDisplacementHandler, FAMILIES

            displacement = NativeDisplacementHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                authority=self.displacement_authority,
                selected_surface=self.contexts.selected_surface,
                context=contextual("stat"),
                draw_direction=(
                    None
                    if self.transaction_rng is None
                    else lambda: self.transaction_rng.randint(1, 4)
                ),
            )
            handlers.update({identity: displacement for identity in FAMILIES})
            from .combat_armor import NativeArmorHandler

            armor = NativeArmorHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                authority=self.displacement_authority,
                rng=rng,
            )
            handlers[1013] = armor

        from .combat_fight_property import NativeFightPropertyHandler

        from .combat_capture_handler import NativeCaptureHandler

        capture = NativeCaptureHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[320] = capture

        from .combat_reflect_runner import NativeReflectRunnerHandler

        reflection = NativeReflectRunnerHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[309] = reflection

        from .combat_fight_property_clear import NativeFightPropertyClearHandler

        property_clear = NativeFightPropertyClearHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
            authority=self.displacement_authority,
        )
        handlers[446] = property_clear
        handlers[447] = NativeFightPropertyHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            authority=self.displacement_authority,
        )

        from .combat_final_modifier import NativeFinalModifierHandler

        handlers[1093] = NativeFinalModifierHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
        )

        from .combat_trigger_value_handler import NativeTriggerValueHandler

        handlers[430] = NativeTriggerValueHandler(
            preview, allocate_uid=allocate, context=contextual("stat")
        )
        from .combat_redirect_runner import NativeRedirectRunnerHandler

        redirect_runner = NativeRedirectRunnerHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[1000] = redirect_runner
        from .combat_source_split_handler import NativeSourceSplitRunnerHandler

        split_runner = NativeSourceSplitRunnerHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[401] = split_runner
        from .combat_morph_handler import NativeMorphHandler

        morph = NativeMorphHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            rng=rng,
        )
        handlers[933] = morph

        from .combat_movement_link import NativeMovementLinkHandler

        movement_link = NativeMovementLinkHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            authority=self.displacement_authority,
        )
        handlers[802] = movement_link

        from .combat_ai_control import NativeAIControlHandler, ai_control_delivery

        ai_control = NativeAIControlHandler(
            preview,
            packets,
            allocate_uid=allocate,
            context=contextual("stat"),
            authority=self.displacement_authority,
            rng=rng,
            delivery=lambda effect, invocation, **arguments: ai_control_delivery(
                preview.id, self.action_id, effect, invocation, **arguments
            ),
        )
        handlers[325] = ai_control
        from .combat_controller_transfer import NativeControllerTransferHandler
        from .combat_native_spell_casting import catalog as controller_definitions

        controller_transfer = NativeControllerTransferHandler(
            preview,
            packets,
            allocate_uid=allocate,
            action_id=self.action_id,
            context=contextual("stat"),
            authority=self.displacement_authority,
            rng=rng,
            definitions=controller_definitions,
            effects=self.effects,
        )
        handlers[207] = controller_transfer
        from .combat_turn_suppression import NativeTurnSuppressionHandler

        turn_suppression = NativeTurnSuppressionHandler(
            preview,
            packets,
            allocate_uid=allocate,
            action_id=self.action_id,
            context=contextual("stat"),
            authority=self.displacement_authority,
            rng=rng,
        )
        handlers[667] = turn_suppression
        from .combat_additional_turn import NativeAdditionalTurnHandler

        additional_turn = NativeAdditionalTurnHandler(
            preview,
            packets,
            allocate_uid=allocate,
            action_id=self.action_id,
            context=contextual("stat"),
            authority=self.displacement_authority,
            rng=rng,
        )
        handlers[666] = additional_turn
        from .combat_turn_duration import NativeTurnDurationHandler

        turn_duration = NativeTurnDurationHandler(
            preview,
            packets,
            allocate_uid=allocate,
            action_id=self.action_id,
            context=contextual("stat"),
            authority=self.displacement_authority,
            rng=rng,
        )
        handlers[668] = turn_duration

        from .combat_carry_handler import NativeCarryHandler
        from .combat_carry_delivery import native_carry_payload, native_carry_packet

        def carry_context(effect, invocation):
            NativeCarryHandler.require_execution_context(invocation)
            return contextual("stat")(effect, invocation)

        def carry_delivery(effect, invocation, *, uid, value, qcl, timing_payload):
            NativeCarryHandler.require_execution_context(invocation)
            payload = native_carry_payload(
                uid=uid,
                base_uid=invocation.base_uid,
                reference=invocation.reference,
                family=effect["effect_class"],
                caster_id=invocation.caster_id,
                target_id=invocation.target_id,
                cell=invocation.cell,
                value=value,
                qcl=qcl,
                timing_payload=timing_payload,
                context_payload=bytes.fromhex(invocation.native_context_hex),
            )
            return native_carry_packet(
                preview.id, self.action_id, payload, family=effect["effect_class"]
            )

        def carry_selected_height(fight, x, y):
            from .combat_qi_surface_catalog import (
                native_qi_surfaces,
                native_qi_surface_provenance,
            )
            from .combat_qi_snapshot import NativeQISnapshot

            provenance = getattr(fight, "native_qi_surface_provenance", None)
            if not isinstance(provenance, dict):
                raise ValueError("Throw requires actual selected-surface provenance")
            map_id = provenance.get("map_id")
            if provenance != native_qi_surface_provenance(map_id):
                raise ValueError("Throw selected-surface provenance mismatch")
            return native_qi_surfaces(map_id).X(
                NativeQISnapshot(fight.native_qi_snapshot), x, y
            )

        carrying = NativeCarryHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=carry_context,
            authority=self.displacement_authority,
            rng=rng,
            delivery=carry_delivery,
            selected_height=carry_selected_height,
        )
        handlers[333] = carrying
        handlers[334] = carrying

        from .combat_triggered_spell_handler import NativeTriggeredSpellHandler

        def execute_triggered_spell(request, effect, invocation):
            from dataclasses import replace
            from .combat_spell_level import NativeSpellBook
            from .combat_native_spell_casting import (
                definition as ability_definition,
                catalog as ability_catalog,
            )
            from .combat_triggered_spell import (
                triggered_spell_plan,
                consume_triggered_costs,
                triggered_spell_scope,
                triggered_spell_level,
                InternalTriggeredAbility,
            )
            from .combat_active_spell import active_spell_scope
            from .combat_cast_events import cast_event_scope
            from .combat_execution_context import constructed_execution_context

            actor = preview.actors[request.caster_id]
            native = self.displacement_authority(preview, actor)
            if not isinstance(native.native_spellbook, NativeSpellBook):
                raise ValueError("Missing actual triggered-spell owned ability book")
            internal = None
            if native.native_spellbook.level(request.spell_id) == 0:
                record = ability_catalog().get(str(request.spell_id))
                maximum = None if record is None else record.get("maximum_level")
                if (
                    self.effects.get(str(invocation.reference)) is not effect
                    or effect["effect_class"] != 426
                ):
                    raise ValueError(
                        "Internal triggered ability lacks compiled dependency authority"
                    )
                internal = InternalTriggeredAbility(
                    invocation.reference, request.spell_id, maximum
                )
            level = triggered_spell_level(request, native, internal)
            partial = dict(
                actor_id=actor.id,
                spell_id=request.spell_id,
                evaluation_level=level,
                target=request.cell,
                target_id=invocation.target_id,
            )
            condition = provider.condition(
                preview, partial, effect, replace(invocation, level=level)
            )
            nested_plan = triggered_spell_plan(
                request,
                actor=actor,
                authority=native,
                condition=condition,
                definition=ability_definition,
                internal_ability=internal,
            )
            nested_plan["target_id"] = invocation.target_id
            nested_plan["native_trigger_source_reference"] = invocation.reference
            # Explicit server policy for the empty installed eGj hook: fresh
            # nested PS constructor, independent of restored incoming PS.
            context_hex = constructed_execution_context().payload().hex()
            with triggered_spell_scope(request):
                consume_triggered_costs(actor, nested_plan, fight=preview)
                from .combat_scene_triggered_failure import (
                    prepare_triggered,
                    settle_triggered,
                )

                scene_failure = prepare_triggered(
                    preview, request, effect, invocation, effects=self.effects
                )
                nested, nested_packets = self(preview, nested_plan)
                with active_spell_scope(
                    preview, request.spell_id, level=level
                ), preview.effect_resolution(), cast_event_scope(
                    nested, nested_plan, origin="nested"
                ):
                    from .combat_breeze_payment_events import replay_paid_breeze_costs
                    from .combat_cost_payment_events import replay_paid_spell_costs

                    if request.native_rhe:
                        replay_paid_spell_costs(nested, nested_plan)
                    replay_paid_breeze_costs(nested, nested_plan)
                    for reference in nested_plan["effect_ids"]:
                        nested.execute(
                            EffectInvocation(
                                reference,
                                level,
                                actor.id,
                                invocation.target_id,
                                request.cell,
                                native_context_hex=context_hex,
                            )
                        )
                # Both outboxes stay private to the parent transaction; a
                # nested failure propagates and aborts the entire parent cast.
                from .combat_spell_usage import consume_queued_usage

                consume_queued_usage(preview, nested_plan, invocation.reference)
                packets.extend(nested_packets)
                settle_triggered(preview, scene_failure)

        triggered_spell = NativeTriggeredSpellHandler(
            preview,
            packets,
            action_id=self.action_id,
            allocate_uid=allocate,
            context=contextual("stat"),
            authority=self.displacement_authority,
            rng=rng,
            executor=execute_triggered_spell,
        )
        handlers[426] = triggered_spell

        from .combat_event_costs import LiveEventCostAuthority

        cost_resolver = (
            None
            if self.displacement_authority is None
            else LiveEventCostAuthority(
                preview,
                actor_authority=self.displacement_authority,
                condition_context=lambda effect, invocation, source_plan: provider.condition(
                    preview, source_plan, effect, invocation
                ),
            )
        )
        if retention is not None:
            retention.cost_resolver = cost_resolver

        def group_level(effect, values, invocation):
            if effect["effect_class"] == 1101:
                from .combat_polynomial_level_group import runtime_child_level

                return runtime_child_level(effect, values, invocation)
            if effect["effect_class"] == 1100:
                from .combat_instance_level_group import runtime_child_level

                return runtime_child_level(effect, values, invocation, preview)
            if effect["effect_class"] in (910, 912):
                return native_cost_group_level(
                    effect,
                    values,
                    invocation,
                    preview.actors,
                    cost_resolver=cost_resolver,
                )
            if effect["effect_class"] == 999:
                from .combat_group_pv import resolve_group_level_pv

                return native_actor_group_level(
                    effect,
                    values,
                    invocation,
                    preview.actors,
                    active=preview.phase == "active",
                    resolve_pv=lambda identity: resolve_group_level_pv(
                        preview, identity
                    ),
                )
            if effect["effect_class"] == 844:
                return native_state_group_level(effect, values, invocation, preview)
            callback = {
                910: native_cost_group_level,
                912: native_cost_group_level,
                913: native_characteristic_group_level,
                1020: native_trigger_group_level,
                1047: native_hp_group_level,
            }[effect["effect_class"]]
            actors = preview.actors
            if effect["effect_class"] in (913, 1047):
                from .combat_group_pv import scoped_group_actors

                actors = scoped_group_actors(preview)
                from .combat_group_pv import group_pa

                return callback(
                    effect,
                    values,
                    invocation,
                    actors,
                    resolve_pa=lambda identity, stat: group_pa(preview, identity, stat),
                )
            return callback(effect, values, invocation, actors)

        from .combat_native_pt import native_pt_preflight

        def transfer_probability(fraction):
            if not isinstance(fraction, (int, float)) or not 0 <= fraction <= 1:
                raise ValueError("Native GT.l transfer fraction required")
            if fraction in (0, 1):
                return fraction == 1
            draw = rng()
            if type(draw) is not float or not 0 <= draw < 1:
                raise ValueError("Native GT.l transaction-private draw required")
            return draw < fraction

        def transfer_skip_second(effect, invocation):
            contexts = provider.native_targets(preview, plan, effect, invocation)
            if contexts.get(invocation.target_id, {}).get("is_eGj") is True:
                return False  # eGj and faO/Qq are distinct native class trees.
            raise ValueError("Missing native faO transfer exception category authority")

        from .combat_random_child_level import random_child_level
        from .combat_distance_level_group import NativeDistanceGroupRunner

        distance_group = NativeDistanceGroupRunner(
            allocate_uid=allocate,
            actor_position=target_position,
            rng=rng,
        )
        handlers[1080] = distance_group

        from .combat_state_managers import selected_area_pv_scope

        from .combat_team_repeat import native_team_repeat_count
        from .combat_scene_area_states import rebind_scene_recipient

        from .combat_condition_cell_batch import (
            NativeConditionContextSource,
            native_cell_batch_factory,
        )

        from .combat_ordinary_events import bind_factory_event_authority

        def preflight(actor_candidates, effect, invocation):
            return native_pt_preflight(
                effect,
                invocation,
                fight=preview,
                candidates=lambda: actor_candidates(effect, invocation),
                native_context=lambda: target_contexts(effect, invocation),
            )

        dispatcher = EffectDispatcher(
            self.effects,
            handlers,
            _building_native_runtime=True,
            resolve=None,
            condition_context=NativeConditionContextSource(
                provider.condition, preview, plan, self.effects
            ),
            probability_accepts=lambda probability, invocation: provider.probability(
                preview, plan, probability, invocation
            ),
            group_cells=contextual("group_cells"),
            multiple_group_candidates=native_resolver.candidate_invocations,
            group_random=rng,
            actor_position=target_position,
            group_retention=retention,
            team_repeat_count=lambda invocation: native_team_repeat_count(
                preview, invocation.caster_id
            ),
            invocation_reconstruction=None,
            transfer_probability=transfer_probability,
            transfer_skip_second=transfer_skip_second,
            random_child_level=lambda parameters: random_child_level(parameters, rng),
            distance_group_runner=distance_group,
            group_execution_scope=lambda invocation: selected_area_pv_scope(
                preview, (invocation.caster_id, invocation.target_id)
            ),
            resolved_population_scope=lambda population: selected_area_pv_scope(
                preview,
                tuple(
                    identity
                    for selected in population
                    for identity in (selected.caster_id, selected.target_id)
                ),
            ),
            group_level=group_level,
            random_group_children=(
                None
                if self.random_group_children is None
                else lambda effect, values, invocation, children: self.random_group_children(
                    preview, plan, effect, values, invocation, children
                )
            ),
            relative_group_children=(
                None
                if self.relative_group_children is None
                else lambda effect, values, invocation, children: self.relative_group_children(
                    preview, plan, effect, values, invocation, children
                )
            ),
        )
        # Rift reconstruction shares this exact transaction source. Native
        # group_random remains its scalar rounding callback, not a Random API.
        dispatcher_owner = FactoryOwnerReference(dispatcher)
        # Resolver closures must not own the dispatcher or retain its original
        # owner after a copy. Bind the owner and resolver in the shared memo.
        native_resolver.actors = FactoryCallback(candidates, dispatcher_owner)
        native_resolver.fresh_group_population = FactoryCallback(
            fresh_group_population, dispatcher_owner
        )
        dispatcher.resolve = FactoryCallback(
            resolver, dispatcher_owner, native_resolver
        )
        dispatcher.pt_preflight = FactoryCallback(preflight, native_resolver.actors)
        dispatcher.invocation_reconstruction = FactoryCallback(
            rebind_scene_recipient, dispatcher_owner
        )
        dispatcher.rift_artifact_rng = self.transaction_rng
        dispatcher.native_condition_cell_batch_factory = native_cell_batch_factory(
            provider, preview, plan, dispatcher
        )
        if self.displacement_authority is not None:
            from .combat_carry_release import execute_carry_release

            def carry_release(owner, fight, effects, effect, invocation, actor):
                return execute_carry_release(
                    fight, effects, owner.execute, invocation, actor
                )

            displacement.carry_release_executor = FactoryCallback(
                carry_release, dispatcher_owner, preview, self.effects
            )

        state = NativeStateHandler(
            preview,
            packets,
            self.state_catalog,
            action_id=self.action_id,
            allocate_uid=allocate,
            rng=rng,
            native_actor_reference=(
                None
                if self.summon_authority is None
                else lambda actor: self.summon_authority(preview, actor).breed_id
            ),
            native_actor_real_level=(
                None
                if self.summon_authority is None
                else lambda actor: self.summon_authority(
                    preview, actor
                ).native_real_level
            ),
            native_active_spell_roots=tuple(plan.get("effect_ids", ())),
            state_spell_level=(
                None
                if self.contexts.state_spell_level is None
                else lambda effect, invocation, reference: self.contexts.state_spell_level(
                    preview, plan, effect, invocation, reference
                )
            ),
            state_random=(
                None
                if self.contexts.state_random is None
                else lambda limit: self.contexts.state_random(preview, plan, limit)
            ),
            context=contextual("state"),
            execute_child=FactoryMethod(dispatcher.execute),
            remove_child_effect=stat.remove,
            applied_state_scope=(
                None if retention is None else retention.applied_state_scope
            ),
        )
        if retention is not None:
            from .combat_retained_runtime import remove_owned_stat

            state.remove_child_effect = lambda uid: remove_owned_stat(stat, uid)
            original_remove_children = FactoryMethod(state.remove_state_children)

            def remove_children(preview, retention, original_remove_children, uid):
                area_uids = tuple(
                    child_uid
                    for child_uid, row in getattr(
                        preview, "native_owned_area_effects", {}
                    ).items()
                    if row.get("state_uid") == uid
                )
                if area_uids:
                    # eWu.aS removes old Qf carriers before creating the new
                    # carrier. Keep the actual old PL available to callbacks.
                    from .combat_retained_runtime import remove_now

                    removal_provider = retention.removal
                    remove_now(
                        retention,
                        retention.view(),
                        area_uids,
                        _provider=removal_provider,
                    )
                    retention.synchronize()
                original_remove_children(uid)
                for child_uid, row in tuple(preview.native_owned_group_effects.items()):
                    if row.get("state_uid") == uid:
                        retention.remove_group(child_uid)

            state.remove_state_children = FactoryCallback(
                remove_children, preview, retention, original_remove_children
            )
        dispatcher.native_state_handler = state
        dispatcher.native_retention = retention
        if (
            getattr(preview, "native_order_trial_constructor", None) is not None
            and state is not None
        ):
            # The dispatcher already owns this handler. Use the same
            # copy-aware backreference as the other synchronous callbacks.
            state.native_order_selection_dispatcher = dispatcher_owner
        if getattr(preview, "native_order_trial", None) is not None:
            if self.displacement_authority is not None:
                displacement.native_order_state_runtime = (state, retention)
            kill.native_order_state_runtime = (state, retention)
        if retention is not None:
            from .combat_event_replay import NativeEventReplay

            dispatcher.replay_event = NativeEventReplay(dispatcher, retention)
            if provider.healing_events is not None:
                healing.event_lifecycle = provider.healing_events(
                    preview, plan, dispatcher.replay_event, retention
                )
                from .combat_ordinary_events import OrdinaryDamageEvents

                if healing.event_lifecycle is not None:
                    from .combat_cost_payment_events import NativeCostPaymentEvents

                    consume_resources.event_lifecycle_factory = (
                        lambda: bind_factory_event_authority(
                            NativeCostPaymentEvents.from_healing(
                                healing.event_lifecycle
                            )
                        )
                    )
                    dispatcher.native_cost_payment_events_factory = (
                        consume_resources.event_lifecycle_factory
                    )
                    from .combat_breeze_payment_events import NativeBreezePaymentEvents

                    dispatcher.native_breeze_payment_events_factory = (
                        lambda: bind_factory_event_authority(
                            NativeBreezePaymentEvents.from_healing(
                                healing.event_lifecycle
                            )
                        )
                    )
                    state.event_lifecycle = healing.event_lifecycle
                    property_clear.event_lifecycle = healing.event_lifecycle
                    capture.event_lifecycle = healing.event_lifecycle
                    reflection.event_lifecycle = healing.event_lifecycle
                    death_script.event_lifecycle = healing.event_lifecycle
                    disabled_spell_level.event_lifecycle = healing.event_lifecycle
                    area_property.event_lifecycle = healing.event_lifecycle
                    distance_group.event_lifecycle = healing.event_lifecycle
                    redirect_runner.event_lifecycle = healing.event_lifecycle
                    split_runner.event_lifecycle = healing.event_lifecycle
                    morph.event_lifecycle = healing.event_lifecycle
                    kill.event_lifecycle = healing.event_lifecycle
                    hp_minimum_set.event_lifecycle = healing.event_lifecycle
                    summon_recall.event_lifecycle = healing.event_lifecycle
                    protected_kill.event_lifecycle = healing.event_lifecycle
                    current_hp_restore.event_lifecycle = healing.event_lifecycle
                    handlers[986].event_lifecycle = healing.event_lifecycle
                    affiliation.event_lifecycle = healing.event_lifecycle
                    ap_as_mp.event_lifecycle = healing.event_lifecycle
                    set_current.event_lifecycle = healing.event_lifecycle
                    if 843 in handlers:
                        handlers[843].event_lifecycle = healing.event_lifecycle
                    if self.summon_authority is not None:
                        summon.event_lifecycle = healing.event_lifecycle
                        captured_summon.event_lifecycle = healing.event_lifecycle
                        character_copy.event_lifecycle = healing.event_lifecycle
                        target_copy.event_lifecycle = healing.event_lifecycle
                    dispatcher.native_clone_authority = (
                        healing.event_lifecycle.authority
                    )
                    damage.event_lifecycle = OrdinaryDamageEvents.from_healing(
                        healing.event_lifecycle
                    )
                    random_earth.parent_events = healing.event_lifecycle
                    random_earth.damage_events = damage.event_lifecycle
                    from .combat_source_split import calculated_source_clone_gate

                    damage.calculated_clone_gate = calculated_source_clone_gate(
                        native_eligibility=ordinary_child_eligibility(
                            contextual("native_targets"),
                            fight=preview,
                            actor_authority=self.summon_authority,
                            retention=retention,
                            special_state_container=lambda row: special_state_container(
                                preview, row
                            ),
                        ),
                    )
                    random_earth.child_execution_gate = dispatcher_child_gate(
                        dispatcher,
                        _factory_owned=True,
                        native_eligibility=ordinary_child_eligibility(
                            contextual("native_targets"),
                            fight=preview,
                            actor_authority=self.summon_authority,
                            retention=retention,
                            special_state_container=lambda row: special_state_container(
                                preview, row
                            ),
                        ),
                    )
                    if self.displacement_authority is not None:
                        from .combat_ordinary_events import OrdinaryDisplacementEvents

                        displacement.event_lifecycle = (
                            OrdinaryDisplacementEvents.from_healing(
                                healing.event_lifecycle
                            )
                        )
                        from .combat_ordinary_events import OrdinaryArmorEvents

                        armor.event_lifecycle = OrdinaryArmorEvents.from_healing(
                            healing.event_lifecycle
                        )
                    movement_link.event_lifecycle = healing.event_lifecycle
                    ai_control.event_lifecycle = healing.event_lifecycle
                    controller_transfer.event_lifecycle = healing.event_lifecycle
                    turn_suppression.event_lifecycle = healing.event_lifecycle
                    additional_turn.event_lifecycle = healing.event_lifecycle
                    turn_duration.event_lifecycle = healing.event_lifecycle
                    carrying.event_lifecycle = healing.event_lifecycle
                    triggered_spell.event_lifecycle = healing.event_lifecycle
                    aura_removal.event_lifecycle = healing.event_lifecycle
                    forced_retirement.event_lifecycle = healing.event_lifecycle
                    spatial_qi.event_lifecycle = healing.event_lifecycle
                    target_aura.event_lifecycle = healing.event_lifecycle
                    stat.event_lifecycle = healing.event_lifecycle
                    resource_fill.event_lifecycle = healing.event_lifecycle
                    maximum.event_lifecycle = healing.event_lifecycle
                    parameter_maximum.event_lifecycle = healing.event_lifecycle
                    reduction.event_lifecycle = healing.event_lifecycle
                    caster_hp_maximum.event_lifecycle = healing.event_lifecycle
                    hp_maximum_reduction.event_lifecycle = healing.event_lifecycle
                    characteristic_swap.event_lifecycle = healing.event_lifecycle
                    characteristic_transfer.event_lifecycle = healing.event_lifecycle
                    world_property.event_lifecycle = healing.event_lifecycle
                    profession.event_lifecycle = healing.event_lifecycle
                    from .combat_ordinary_events import OrdinaryResourceLossEvents

                    loss.event_lifecycle = OrdinaryResourceLossEvents.from_healing(
                        healing.event_lifecycle
                    )
                    if self.displacement_authority is not None:
                        from .combat_collision_source import (
                            NativeCollisionSourceAuthority,
                        )
                        from .combat_collision_resource import (
                            NativeCollisionResourceExecutor,
                        )
                        from .combat_displacement_collision import apply_collision
                        from wakfu_server.paths import DATA_ROOT
                        import json

                        collision_source = (
                            NativeCollisionSourceAuthority.from_native_catalog()
                        )
                        collision_definition = protocol_catalog.load(
                            DATA_ROOT / "collision-effect.json"
                        )

                        def collision_context(effect, invocation):
                            collision_source.definition(effect, invocation)
                            context = provider.stat(preview, plan, effect, invocation)
                            if context.retained or context.timer is not None:
                                raise ValueError(
                                    "Native eVI requires instant null-PL timing"
                                )
                            return context

                        collision_lifecycle = OrdinaryResourceLossEvents.from_healing(
                            healing.event_lifecycle
                        )
                        collision_lifecycle.synthetic_authority = collision_source
                        bind_factory_event_authority(collision_lifecycle)

                        def collision_properties(actor):
                            authority = self.displacement_authority
                            if not callable(getattr(authority, "properties", None)):
                                raise ValueError(
                                    "Missing native collision property authority"
                                )
                            return frozenset(authority.properties(preview, actor))

                        collision_loss = NativeResourceLossHandler(
                            preview,
                            packets,
                            action_id=self.action_id,
                            allocate_uid=allocate,
                            context=collision_context,
                            rng=rng,
                            properties=collision_properties,
                            secondary_state=None,
                            event_lifecycle=collision_lifecycle,
                            delivery=lambda *args: None,
                        )

                        def collision_characteristic(actor, characteristic):
                            if getattr(actor, "native_is_area", False):
                                from .combat_state_managers import registered_area_pv
                                from .combat_effect_area import native_effect_areas
                                from .combat_fake_fighter import verified_fake_fighter

                                actual = registered_area_pv(preview, actor.id)
                                row = getattr(preview, "native_effect_areas", {}).get(
                                    actor.id
                                )
                                if row is None:
                                    row = getattr(
                                        preview, "native_retired_area_managers", {}
                                    ).get(actor.id)
                                if (
                                    actual is None
                                    or row.get("native_area_contract") != "faW"
                                ):
                                    raise ValueError(
                                        "Unaudited native area AP presence"
                                    )
                                prototype = native_effect_areas().get(
                                    str(row["reference"])
                                )
                                constructor = verified_fake_fighter(row, prototype)
                                return (
                                    characteristic in constructor["characteristic_ids"]
                                )
                            metadata = self.displacement_authority(preview, actor)
                            if metadata.targeting.get("is_eGj") is not True:
                                raise ValueError(
                                    "Missing actual native collision fighter"
                                )
                            collision_properties(actor)
                            if not isinstance(actor.effect_stats, dict):
                                raise ValueError(
                                    "Missing complete collision characteristic map"
                                )
                            return characteristic in actor.effect_stats

                        collision_executor = NativeCollisionResourceExecutor(
                            collision_loss,
                            collision_definition,
                            characteristic_present=collision_characteristic,
                        )
                        collision_loss.delivery = FactoryMethod(
                            collision_executor.delivery
                        )
                        dispatcher.native_collision_resource_executor = (
                            collision_executor
                        )

                        def execute_collision(
                            dispatcher,
                            retention,
                            collision_executor,
                            allocate,
                            effect,
                            invocation,
                            *,
                            uid,
                            value,
                            displaced_id,
                            collider_id,
                            loss_ap
                        ):
                            definition = retention.definition(effect, invocation)
                            return apply_collision(
                                invocation=invocation,
                                uid=uid,
                                value=value,
                                displaced_id=displaced_id,
                                collider_id=collider_id,
                                loss_ap=loss_ap,
                                ap_loss_executor=collision_executor,
                                replay=dispatcher.replay_event,
                                clone_authority=dispatcher.native_clone_authority,
                                allocate_clone_uid=allocate,
                                suppresses_level_one=definition[
                                    "event_suppresses_level_one"
                                ]
                                or 5 in effect["native_effect_flags"],
                                suppresses_all=6 in effect["native_effect_flags"],
                                suppressed=False,
                            )

                        displacement.collision_executor = FactoryCallback(
                            execute_collision,
                            dispatcher_owner,
                            retention,
                            collision_executor,
                            allocate,
                        )

                def prepare(effect, values, invocation):
                    if effect["effect_class"] in (635, 636):
                        return random_earth.prepare(effect, values, invocation)
                    if effect["effect_class"] == 207:
                        return controller_transfer.prepare(effect, values, invocation)
                    if effect["effect_class"] == 421 and dispel is not None:
                        return dispel.prepare(effect, values, invocation)
                    if effect["effect_class"] == 982 and state_cleanup is not None:
                        return state_cleanup.prepare(effect, values, invocation)
                    if effect["effect_class"] in container_cleanup:
                        return container_cleanup[effect["effect_class"]].prepare(
                            effect, values, invocation
                        )
                    if (
                        effect["effect_class"] in (327, 328, 342)
                        and order_hooks is not None
                    ):
                        return order_hooks.prepare(effect, values, invocation)
                    if effect["effect_class"] == 808:
                        return ap_as_mp.prepare(effect, values, invocation)
                    if effect["effect_class"] == 316:
                        return aura_removal.prepare(effect, values, invocation)
                    if effect["effect_class"] == 934:
                        return forced_retirement.prepare(effect, values, invocation)
                    if effect["effect_class"] == 937:
                        return spatial_qi.prepare(effect, values, invocation)
                    if effect["effect_class"] == 338:
                        return target_aura.prepare(effect, values, invocation)
                    if effect["effect_class"] == 1030:
                        return affiliation.prepare(effect, values, invocation)
                    if (
                        effect["effect_class"] in (843, 909, 911, 1021)
                        and effect["effect_class"] in handlers
                    ):
                        return handlers[effect["effect_class"]].prepare(
                            effect, values, invocation
                        )
                    if effect["effect_class"] == 28:
                        return kill.prepare(effect, values, invocation)
                    if effect["effect_class"] == 250:
                        return caster_hp_maximum.prepare(effect, values, invocation)
                    if effect["effect_class"] == 830:
                        return hp_minimum_set.prepare(effect, values, invocation)
                    if effect["effect_class"] == 332:
                        return protected_kill.prepare(effect, values, invocation)
                    if effect["effect_class"] == 196:
                        return current_hp_restore.prepare(effect, values, invocation)
                    if effect["effect_class"] in SET_CURRENT_FAMILIES:
                        return set_current.prepare(effect, values, invocation)
                    if effect["effect_class"] == 320:
                        return capture.prepare(effect, values, invocation)
                    if effect["effect_class"] == 309:
                        return reflection.prepare(effect, values, invocation)
                    if effect["effect_class"] == 446:
                        return property_clear.prepare(effect, values, invocation)
                    if effect["effect_class"] == 47:
                        return disabled_spell_level.prepare(effect, values, invocation)
                    if effect["effect_class"] == 451:
                        return area_property.prepare(effect, values, invocation)
                    if effect["effect_class"] == 1080:
                        return distance_group.prepare(effect, values, invocation)
                    if effect["effect_class"] == 1000:
                        return redirect_runner.prepare(effect, values, invocation)
                    if effect["effect_class"] == 401:
                        return split_runner.prepare(effect, values, invocation)
                    if effect["effect_class"] == 933:
                        return morph.prepare(effect, values, invocation)
                    if effect["effect_class"] == 1099:
                        return death_script.prepare(effect, values, invocation)
                    if effect["effect_class"] == 449:
                        return world_property.prepare(effect, values, invocation)
                    if effect["effect_class"] in PROFESSION_FAMILIES:
                        return profession.prepare(effect, values, invocation)
                    if effect["effect_class"] == 1070:
                        return characteristic_transfer.prepare(
                            effect, values, invocation
                        )
                    if effect["effect_class"] == 1049:
                        return characteristic_swap.prepare(effect, values, invocation)
                    if effect["effect_class"] == 21:
                        return hp_maximum_reduction.prepare(effect, values, invocation)
                    if effect["effect_class"] in (56, 57, 192):
                        return reduction.prepare(effect, values, invocation)
                    if effect["effect_class"] in (20, 31, 41, 191, 991):
                        return maximum.prepare(effect, values, invocation)
                    if (
                        self.summon_authority is not None
                        and effect["effect_class"] == 307
                    ):
                        return summon.prepare(effect, values, invocation)
                    if (
                        self.summon_authority is not None
                        and effect["effect_class"] == 324
                    ):
                        return captured_summon.prepare(effect, values, invocation)
                    if (
                        self.summon_authority is not None
                        and effect["effect_class"] == 1002
                    ):
                        return character_copy.prepare(effect, values, invocation)
                    if (
                        self.summon_authority is not None
                        and effect["effect_class"] == 994
                    ):
                        return target_copy.prepare(effect, values, invocation)
                    if (
                        self.summon_authority is not None
                        and effect["effect_class"] == 839
                    ):
                        return three_spell_copy.prepare(effect, values, invocation)
                    if effect["effect_class"] == 304:
                        return state.prepare(effect, values, invocation)
                    if effect["effect_class"] == 321:
                        return handlers[321].prepare(effect, values, invocation)
                    if (
                        self.displacement_authority is not None
                        and effect["effect_class"] == 1013
                    ):
                        return armor.prepare(effect, values, invocation)
                    if (
                        self.displacement_authority is not None
                        and effect["effect_class"] in FAMILIES
                    ):
                        return displacement.prepare(effect, values, invocation)
                    if effect["effect_class"] == 802:
                        return movement_link.prepare(effect, values, invocation)
                    if effect["effect_class"] in (48, 55):
                        return loss.prepare(effect, values, invocation)
                    if effect["effect_class"] in RESOURCE_FILL_FAMILIES:
                        return resource_fill.prepare(effect, values, invocation)
                    current_row = stat.registry.get(str(effect["effect_class"]))
                    if current_row is not None and current_row["runner"] in (
                        "eWQ",
                        "eWR",
                    ):
                        return stat.prepare(effect, values, invocation)
                    if effect["effect_class"] in HEAL_ELEMENTS:
                        return healing.prepare(effect, values, invocation)
                    if effect["effect_class"] in DAMAGE_FAMILIES:
                        return damage.prepare(effect, values, invocation)
                    return invocation

                dispatcher.prepare_effect = prepare
            if self.healing_event_authority is not None:
                from .combat_event_replay import NativeHealingEventEmitter

                healing.emit_events = NativeHealingEventEmitter(
                    dispatcher.replay_event,
                    self.healing_event_authority,
                    preview=preview,
                    plan=plan,
                )
        elif self.healing_event_authority is not None:
            raise ValueError(
                "Healing event replay requires a complete retained-effect runtime"
            )
        if retention is not None:
            state.register_subscription = FactoryMethod(
                dispatcher.register_subscription
            )
        handlers[304] = state
        timing = NativeEffectTimingProvider(self.state_catalog)

        def reapply(effect, reference, level, invocation):
            context = timing.state_reference(
                preview, plan, effect, invocation, reference, level
            )
            return state.apply_reference(
                effect, invocation, reference, level, carrier_context=context
            )

        def resource_secondary(
            retention,
            state,
            timing,
            preview,
            resource_handler,
            effect,
            invocation,
            uid,
            caster,
            target,
            parameters,
            resource_plan,
        ):
            from dataclasses import asdict, replace

            if resource_handler.event_lifecycle is None or retention is None:
                raise ValueError(
                    "Native eVZ secondary state requires complete lifecycle authority"
                )
            # Native eVZ.d constructs eVR.j(params,fyW.guR) and eWu.a(...),
            # whose PL is null, caster/receiver the loss target, critical false.
            source = resource_handler.event_lifecycle.source(
                effect,
                invocation,
                uid=uid,
                value=resource_plan.actual,
                channel=3,
                plan=resource_plan,
            )
            secondary = replace(
                invocation,
                reference=-4,
                level=0,
                caster_id=caster,
                target_id=target,
                cell=preview.actors[target].position,
                base_uid=None,
                state_uid=None,
                native_context_hex=None,
                native_trigger_context=asdict(source),
                native_running_uid=None,
                native_value_scope=None,
                native_explicit_target=True,
                native_retained_container={"present": False},
            )
            context = timing.direct_state_reference(
                preview, secondary, parameters[0], parameters[2], critical=False
            )
            # eVZ.d attaches eVR.j to this directly constructed eWu. Its
            # synthetic PK has no flags or target masks; its PL is null.
            # 304 identifies the eWu runner for the shared corpse policy,
            # not eVR's native action (-1). Do not inherit the loss PK: a
            # parent corpse bypass does not authorize this fresh carrier.
            applying_effect = dict(
                native_definition_class="eVR",
                reference=-4,
                effect_class=304,
                native_effect_flags=[],
                target_masks=[[] for _ in range(7)],
            )
            return retention.apply_state_reference(
                state,
                secondary,
                parameters[0],
                parameters[2],
                carrier_context=context,
                applying_effect=applying_effect,
            )

        loss_owner = FactoryOwnerReference(loss)
        loss.secondary_state = FactoryCallback(
            resource_secondary, retention, state, timing, preview, loss_owner
        )
        if collision_loss is not None:
            collision_loss_owner = FactoryOwnerReference(collision_loss)
            collision_loss.secondary_state = FactoryCallback(
                resource_secondary,
                retention,
                state,
                timing,
                preview,
                collision_loss_owner,
            )

        handlers[321] = NativeStateDecurseHandler(
            preview,
            packets,
            self.state_catalog,
            action_id=self.action_id,
            state_handler=state,
            reapply_state=reapply,
            allocate_uid=allocate,
            rng=rng,
            event_lifecycle=state.event_lifecycle,
        )
        if retention is not None:
            from .combat_dispel import NativeDispelHandler

            dispel = NativeDispelHandler(
                view_provider=retention.view,
                removal_provider=retention.removal,
                allocate_uid=allocate,
                rng=rng,
                event_lifecycle=healing.event_lifecycle,
            )
            handlers[421] = dispel
            from .combat_state_cleanup import NativeStateCleanupHandler

            state_cleanup = NativeStateCleanupHandler(
                retention,
                allocate_uid=allocate,
                rng=rng,
                event_lifecycle=healing.event_lifecycle,
            )
            handlers[982] = state_cleanup
            from .combat_container_cleanup import NativeContainerCleanupHandler

            for family in (1031, 1033):
                container_cleanup[family] = NativeContainerCleanupHandler(
                    retention,
                    family=family,
                    allocate_uid=allocate,
                    rng=rng,
                    event_lifecycle=healing.event_lifecycle,
                )
                handlers[family] = container_cleanup[family]
            from .combat_native_order_hooks import NativeOrderHookHandler

            order_hooks = NativeOrderHookHandler(
                preview,
                packets,
                action_id=self.action_id,
                allocate_uid=allocate,
                context=contextual("stat"),
                retention=retention,
                rng=rng,
                actor_authority=self.summon_authority,
            )
            order_hooks.event_lifecycle = healing.event_lifecycle
            for family in (327, 328, 342):
                handlers[family] = order_hooks
            _bind_handler_events(handlers, healing, bind_factory_event_authority)
            for kind, handler in tuple(handlers.items()):
                handlers[kind] = retention.wrap(handler, state=kind in (304, 321))
        from .combat_effect_area_events import NativeAreaEventRuntime
        from .combat_effect_area import native_effect_areas

        dispatcher.native_area_events = NativeAreaEventRuntime(
            preview,
            dispatcher,
            definitions=native_effect_areas(),
            target_authority=(
                self.displacement_authority
                if self.displacement_authority is not None
                else self.summon_authority
            ),
            area_affiliation=self.contexts.area_affiliation,
        )
        if getattr(preview, "native_order_trial", None) is not None:
            summon.native_order_birth_areas = dispatcher.native_area_events
        from .rift_native_gameplay import (
            apply_artifact_collection,
            artifact_contact_eligible,
        )

        dispatcher.native_area_events.artifact_collected = FactoryCallback(
            apply_artifact_collection, dispatcher_owner
        )
        dispatcher.native_area_events.artifact_contact_eligible = (
            lambda **contact: artifact_contact_eligible(preview, **contact)
        )
        carrying.area_events = dispatcher.native_area_events
        import os

        if os.environ.get("WAKFU_NATIVE_AREA_CALLBACKS", "1") == "1":
            stat.area_events = dispatcher.native_area_events
            resource_fill.area_events = dispatcher.native_area_events
            if self.displacement_authority is not None:
                displacement.area_events = dispatcher.native_area_events
            if retention is not None:
                area_handler.on_created = dispatcher.native_area_events.created
                from .combat_encounter_area_activation import (
                    post_registration_activation,
                )

                area_handler.on_post_retention_registration = FactoryCallback(
                    post_registration_activation, dispatcher_owner
                )
                from .combat_microbot_rails import synchronize_microbot_rails
                from .combat_effect_area_codec import area_retirement

                area_handler_owner = FactoryOwnerReference(area_handler)

                def publish_microbot_rails(
                    preview,
                    packets,
                    action_id,
                    allocate,
                    area_handler,
                    dispatcher,
                    owner_id,
                ):
                    synchronize_microbot_rails(
                        preview,
                        owner_id,
                        packets=packets,
                        action_id=action_id,
                        allocate_uid=allocate,
                        allocate_area_uid=area_handler.allocate_area_uid,
                        affiliation=area_handler.area_affiliation(preview, owner_id),
                        callbacks=dispatcher.native_area_events,
                    )

                dispatcher.native_area_events.microbot_network_changed = (
                    FactoryCallback(
                        publish_microbot_rails,
                        preview,
                        packets,
                        self.action_id,
                        allocate,
                        area_handler_owner,
                        dispatcher_owner,
                    )
                )
                dispatcher.native_area_events.area_removed = (
                    lambda area_uid: packets.append(
                        area_retirement(preview.id, self.action_id, area_uid)
                    )
                )
                area_removal.events = dispatcher.native_area_events
                area_reference_removal.events = dispatcher.native_area_events
                retention.area_events = dispatcher.native_area_events
        if (
            retention is not None
            and hasattr(preview, "native_delay_queue")
            and getattr(dispatcher, "native_clone_authority", None) is not None
        ):
            from .combat_native_delayed_effects import NativeDelayedEffects

            dispatcher.native_delays = NativeDelayedEffects(
                dispatcher, retention, healing.event_lifecycle
            )
        from .combat_operation_registry import bind_runtime_contracts

        dispatcher.operation_contracts = bind_runtime_contracts(
            handlers,
            characteristic_registry=self.characteristic_registry,
            set_current_families=SET_CURRENT_FAMILIES,
        )
        vars(dispatcher).pop("_initial_handlers", None)
        dispatcher.operation_support_for_family = dispatcher.operation_contracts.get
        if (
            getattr(preview, "native_spirit_scene_admission", None) is not None
            or (getattr(preview, "native_encounter_scene", None) or {})
            .get("descriptor", {})
            .get("ball_goals")
            is not None
        ):
            dispatcher.native_scene_root_observer = FactoryCallback(
                _deliver_scene_terminal, dispatcher_owner, preview
            )
        if retention is not None and any(
            handler is stat or getattr(handler, "native_wrapped_handler", None) is stat
            for handler in handlers.values()
        ):
            retention.stat_handler = FactoryOwnerReference(stat)
        area_lesson = getattr(preview, "rii_area_lesson_contract", None)
        if isinstance(area_lesson, dict) and area_lesson.get("native_lesson") is True:
            from wakfu_server.achievements.rii_area_runtime import prepare_population

            dispatcher.native_population_preparation = FactoryCallback(
                prepare_population, preview
            )
        dispatcher._structural_index_factory = self
        # These components are owned by this dispatcher. Reading their binding
        # still returns the exact object, never a weak proxy.
        for name in (
            "native_area_events",
            "replay_event",
            "native_condition_cell_batch_factory",
            "native_delays",
        ):
            component = getattr(dispatcher, name, None)
            if component is not None:
                component.dispatcher = dispatcher_owner
        from .combat_scene_area_states import install as install_area_scene_states

        install_area_scene_states(preview, dispatcher)
        return dispatcher, packets
