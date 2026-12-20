"""Class-agnostic eXt handler for the common effect dispatcher.

Actor snapshots and resolver decisions must be authoritative. Construct this
handler on a transaction preview; its outbox is emitted only after the whole
spell succeeds. Unsupported modes/flags fail before changing any resources.
"""

from contextlib import nullcontext
from dataclasses import dataclass, replace
from .combat_vitality_execution import (
    plan_damage_consumption,
    apply_damage_consumption,
)
from .combat_runner_target import (
    bind_runner_target,
    runner_target_invocation,
    samarilion_damage_scope,
)
from .combat_damage_parameters import (
    interpret_damage_parameters,
    interpret_damage_flags,
    damage_mastery_context,
)
from .combat_damage_healing import damage_amount, consume_damage, DAMAGE_FAMILIES
from .combat_effects import direct_damage
from .combat_damage_source import native_damage_source, plain_area_source


@dataclass(frozen=True)
class DamageExecutionContext:
    critical: bool
    front: bool
    blocked: bool | None
    executable: bool
    container_type: int | None
    ignore_resistance_cap: bool
    localization: str | None = None


def _snapshot(actor):
    if plain_area_source(actor):
        # Plain faV has no PA; verified fbc traps own a distinct native PA.
        # Copy it because damage calculation may prepare local statistics.
        characteristics = actor.native_characteristics
        if characteristics is None:
            return {}
        if not isinstance(characteristics, dict) or any(
            type(k) is not int or type(v) is not int for k, v in characteristics.items()
        ):
            raise ValueError("Invalid native area damage characteristics")
        return dict(characteristics)
    if (
        not isinstance(actor.effect_stats, dict)
        or not isinstance(actor.effect_maxima, dict)
        or actor.effect_frozen is None
        or type(actor.physical_radius) is not int
        or actor.physical_radius < 0
    ):
        raise ValueError("Missing complete native damage actor snapshot")
    if any(type(k) is not int for k in actor.effect_frozen):
        raise ValueError("Invalid native frozen characteristics")
    if any(
        type(k) is not int or type(v) is not int for k, v in actor.effect_stats.items()
    ):
        raise ValueError("Invalid native damage characteristics")
    for identity in (92, 97, 100):
        if identity not in actor.effect_stats or actor.effect_stats[identity] < 0:
            raise ValueError("Missing native absorption characteristic")
    if (
        type(actor.effect_maxima.get(92)) is not int
        or actor.effect_maxima[92] < actor.effect_stats[92]
    ):
        raise ValueError("Missing native virtual HP maximum")
    return actor.effect_stats


def _wall_target(fight, identity, *, allow_completed=False):
    """Resolve a registered HP-owning area without inserting it into actors."""
    row = getattr(fight, "native_effect_areas", {}).get(identity)
    if not isinstance(row, dict) or row.get("native_area_contract") not in (
        "fbd",
        "faW",
    ):
        return None
    from .combat_area_authority import area_guards
    from .combat_effect_area import native_effect_areas
    from .combat_effect_area_targets import area_targets
    from .combat_wall_area import verified_wall_constructor, wall_damage_snapshot

    definition = native_effect_areas().get(str(row.get("reference")))
    fake = row["native_area_contract"] == "faW"
    if fake:
        from .combat_fake_fighter import verified_fake_fighter
        from .combat_fake_fighter_resources import fake_fighter_damage_snapshot

        constructor = verified_fake_fighter(row, definition)
        if 1 not in constructor["characteristic_ids"]:
            return None
        snapshot = fake_fighter_damage_snapshot(row, definition)
    else:
        constructor = verified_wall_constructor(row, definition)
        snapshot = wall_damage_snapshot(row, definition)
    guards = area_guards(fight, identity)
    if not allow_completed and (guards["baG"] or guards["baK"]):
        raise ValueError("Native fbd damage target is not an active Qq PV")
    target = next((item for item in area_targets(fight) if item.id == identity), None)
    if target is None:
        raise ValueError("Missing registered native fbd damage target")
    return dict(
        row=row,
        constructor=constructor,
        definition=definition,
        target=target,
        snapshot=snapshot,
    )


class NativeDamageHandler:
    native_runner_value_verified = True

    def __init__(
        self,
        fight,
        packets,
        *,
        action_id,
        allocate_uid,
        context,
        rng,
        block_after_calculation=None,
    ):
        self.fight, self.packets = fight, packets
        self.action_id, self.allocate_uid = action_id, allocate_uid
        self.context, self.rng = context, rng
        self.block_after_calculation = block_after_calculation
        self.event_lifecycle = None
        self.prepared = {}
        self.final_modifiers = {}
        self.runner_modifiers = {}
        self.retention = None

    def _damage_parameters(
        self, effect, invocation, *, source, target_hp, target_max_hp
    ):
        return interpret_damage_parameters(
            effect["parameters"],
            invocation.level,
            hp_context=dict(
                (
                    {}
                    if plain_area_source(source)
                    else dict(source_hp=source.hp, source_max_hp=source.max_hp)
                ),
                target_hp=target_hp,
                target_max_hp=target_max_hp,
            ),
            rng=self.rng,
        )

    def native_eligibility(self, effect, invocation):
        callback = getattr(self, "target_eligibility", None)
        if callback is None:
            return True  # Unsourced arithmetic components retain their legacy API.
        allowed = callback(effect, invocation)
        if type(allowed) is not bool:
            raise ValueError("Missing native target execution eligibility")
        return allowed

    def _context_amount(self, amount, invocation):
        from .combat_value_transfer import apply_context_value

        return apply_context_value(
            amount,
            (
                None
                if invocation.native_context_hex is None
                else bytes.fromhex(invocation.native_context_hex)
            ),
        )

    def _calculate(self, effect, invocation, *, additional_final=0, runner=None):
        from .combat_native_actor_lookup import native_actor

        source = native_damage_source(self.fight, invocation.caster_id)
        target = native_actor(self.fight, invocation.target_id)
        if source is not None and target is None:
            from .combat_area_damage_guard import (
                area_damage_has_no_resources,
                completed_wall_without_ko_pa,
            )

            completed_wall = completed_wall_without_ko_pa(
                self.fight, invocation.target_id
            )
            if completed_wall or area_damage_has_no_resources(
                self.fight, invocation.target_id
            ):
                if (
                    self.fight.phase != "active"
                    or self.fight.current is None
                    or effect["effect_class"] not in DAMAGE_FAMILIES
                ):
                    raise ValueError("Invalid native partial PV damage context")
                # eXt.C returns before arithmetic for absent sgC/shQ, or
                # calculates literal1 for an already completed PV.
                return (
                    None,
                    {
                        "native_no_resources": True,
                        "native_completed_wall": completed_wall,
                    },
                    1 if completed_wall else 0 if runner is None else runner.value,
                )
        wall = (
            None
            if target is not None
            else _wall_target(self.fight, invocation.target_id)
        )
        if (
            source is None
            or target is None
            and wall is None
            or self.fight.phase != "active"
            or self.fight.current is None
            or effect["effect_class"] not in DAMAGE_FAMILIES
        ):
            raise ValueError("Invalid native damage actors or fight")
        source_stats = _snapshot(source)
        target_stats = (
            wall["snapshot"]["stats"] if wall is not None else _snapshot(target)
        )
        target_hp = wall["snapshot"]["current_hp"] if wall is not None else target.hp
        target_max_hp = (
            wall["snapshot"]["maximum_hp"] if wall is not None else target.max_hp
        )
        target_position = (
            wall["target"].position if wall is not None else target.position
        )
        target_radius = (
            wall["target"].physical_radius
            if wall is not None
            else target.physical_radius
        )
        context = self.context(effect, invocation)
        if not isinstance(context, DamageExecutionContext):
            raise ValueError("Missing native damage execution context")
        if any(
            type(v) is not bool
            for v in (
                context.critical,
                context.front,
                context.executable,
                context.ignore_resistance_cap,
            )
        ):
            raise ValueError("Unknown damage execution flags")
        if type(context.blocked) is not bool and not (
            context.blocked is None and callable(self.block_after_calculation)
        ):
            raise ValueError(
                "Native block result or post-calculation RNG callback required"
            )
        flags = effect.get("native_effect_flags")
        if flags is None or "native_localization_enabled" not in effect:
            raise ValueError("Missing exported native damage flags")
        interpreted = interpret_damage_flags(
            flags,
            container_type=context.container_type,
            executable=context.executable,
            actors_present=True,
        )
        # eXt.bcd overrides eZR and always permits the KO gate. Flag15
        # (CAN_BE_EXECUTED_ON_KO) therefore adds no arithmetic or eligibility
        # change to this runner. Owned KO/revival lifecycle remains guarded.
        # eVl.rwA (3) is DONT_DISPLAY_ZONE, consumed only by aJs
        # client zone preview. eXt calculation/gates and wire remain identical.
        # eVl.rwX (27), DONT_SPOT_INVI_IN_AI, suppresses AI position updates
        # for hidden fighters. eXt does not read it. Retain it on the source.
        # AI observations already omit hidden opponents, including damage
        # evidence involving them (jondo_snapshot and world_bridge).
        # eVl.rxb (31), BOMB_EFFECT, classifies the source. Native eXt has
        # no arithmetic or event override for this tag; keep it on the source.
        unknown = set(interpreted["unhandled_flags"]) - {
            3,
            4,
            5,
            6,
            15,
            17,
            22,
            23,
            24,
            27,
            31,
        }
        ordering_flags = unknown.intersection({8, 14, 26})
        if ordering_flags:
            # faK selects faI (8), faF (14), or faG (26) before the target cap.
            # The resolver supplies actual PA/XY operands; eXt owns neither sort.
            # Retain the same exported identity guard used by group runners.
            from .combat_target_ordering import validate_native_target_ordering_identity

            validate_native_target_ordering_identity(effect, invocation.reference)
            unknown.difference_update(ordering_flags)
        if unknown:
            raise ValueError(f"Unsupported native damage flags: {sorted(unknown)}")
        if not context.executable:
            return context, interpreted, None
        if wall is None:
            from .combat_runner_target_life import verify_runner_target_life

            verify_runner_target_life(self.fight, target, effect, invocation=invocation)
        if context.blocked and not interpreted["block_enabled"]:
            raise ValueError("Blocked result conflicts with native effect flags")
        parameters = self._damage_parameters(
            effect,
            invocation,
            source=source,
            target_hp=target_hp,
            target_max_hp=target_max_hp,
        )
        mastery = damage_mastery_context(
            flags,
            source_xy=source.position[:2],
            target_xy=target_position[:2],
            source_radius=0 if plain_area_source(source) else source.physical_radius,
            target_radius=target_radius,
            source_total_hp=(
                None if plain_area_source(source) else source.hp + source_stats[92]
            ),
            source_total_max_hp=(
                None
                if plain_area_source(source)
                else source.max_hp + source.effect_maxima[92]
            ),
            source_has_berserk=not plain_area_source(source),
        )
        from .combat_boss_outgoing_policy import (
            outgoing_score_final,
            outgoing_level_factor_bp,
        )

        additional_final += outgoing_score_final(self.fight, source)
        amount = damage_amount(
            parameters["base"],
            effect["effect_class"],
            source_stats,
            target_stats,
            coefficient_mask=parameters["coefficient_mask"],
            rng=self.rng,
            arithmetic_context=dict(
                mastery,
                critical=context.critical,
                front=context.front if effect["native_localization_enabled"] else True,
                indirect=interpreted["indirect"],
                additional_final=additional_final,
                encounter_multiplier_bp=outgoing_level_factor_bp(self.fight, source),
                additional_mastery=0 if runner is None else runner.additional_mastery,
                additional_resistance=(
                    0 if runner is None else runner.additional_resistance
                ),
                ignore_resistance_cap=context.ignore_resistance_cap,
                localization=(
                    context.localization
                    if effect["native_localization_enabled"]
                    else "FRONT"
                ),
            ),
        )
        # eXt.fOC samples BLOCK after fau arithmetic and before bbJ criteria/RNG.
        if context.blocked is None:
            blocked = self.block_after_calculation(effect, invocation)
            if type(blocked) is not bool:
                raise ValueError("Unknown native post-calculation BLOCK result")
            context = replace(context, blocked=blocked)
        amount = self._context_amount(amount, invocation)
        return context, interpreted, amount

    def prepare(self, effect, values, invocation):
        if self.event_lifecycle is None:
            return invocation
        return self._prepare_uid(effect, values, invocation, self.allocate_uid())

    def _prepare_uid(self, effect, values, invocation, uid):
        invocation = replace(invocation, native_running_uid=uid)
        from .combat_final_modifier import NativeFinalModifier

        modifier = NativeFinalModifier(uid, effect["effect_class"])
        self.final_modifiers[uid] = modifier
        from .combat_trigger_value_modifier import NativeRunnerAmount

        runner = NativeRunnerAmount(uid, effect["effect_class"], rng=self.rng)
        self.runner_modifiers[uid] = runner
        bind_runner_target(runner, invocation)
        from .combat_attack_preparation import deliver_attack_preparation

        try:
            deliver_attack_preparation(
                self.event_lifecycle,
                effect,
                invocation,
                uid=uid,
                final_modifier=modifier,
                runner_modifier=runner,
            )
            self.event_lifecycle.phase(
                effect,
                invocation,
                uid=uid,
                final_modifier=modifier,
                runner_modifier=runner,
                value=0,
                channel=1,
                blocked=False,
                localization="FRONT",
            )
            invocation = runner_target_invocation(runner, invocation)
            self.prepared[uid] = self._calculate(
                effect, invocation, additional_final=modifier.value, runner=runner
            )
            return invocation
        except Exception:
            self.cancel_prepared(invocation)
            raise

    def prepare_activation(self, effect, values, invocation, *, clone_uid):
        # Qe.k owns this new clone UID; the original listener stays registered.
        if (
            effect.get("effect_class") != 1
            or type(clone_uid) is not int
            or not 0 < clone_uid < (1 << 63)
            or invocation.native_running_uid is not None
            or type(invocation.base_uid) is not int
            or invocation.base_uid <= 0
            or clone_uid in self.prepared
        ):
            raise ValueError("Missing audited subscribed eXt clone authority")
        if not isinstance(invocation.native_trigger_context, dict):
            # An owned end-turn notification has no native source runner.
            # Require the exact context installed during live publication.
            boundary = invocation.native_turn_boundary_context
            if (
                invocation.native_trigger_context is not None
                or invocation.native_cast_boundary_context is not None
                or invocation.native_movement_boundary_context is not None
                or not isinstance(boundary, dict)
                or boundary.get("event_id") != 1002
            ):
                raise ValueError("Missing audited subscribed eXt clone authority")
            from .combat_external_turn_recipient import qualified_boundary_actor

            qualified_boundary_actor(self.fight, turn_context=boundary)
        listener = getattr(self.fight, "native_owned_group_effects", {}).get(
            invocation.base_uid
        )
        if (
            listener is None
            or listener.get("effect_class") != 1
            or listener.get("invocation", {}).get("reference") != invocation.reference
        ):
            raise ValueError("Missing subscribed eXt original listener")
        if self.event_lifecycle is None:
            raise ValueError("Missing subscribed eXt event lifecycle")
        return self._prepare_uid(effect, values, invocation, clone_uid)

    def cancel_prepared(self, invocation):
        uid = invocation.native_running_uid
        self.prepared.pop(uid, None)
        self.final_modifiers.pop(uid, None)
        self.runner_modifiers.pop(uid, None)

    def __call__(self, effect, values, invocation):
        uid = invocation.native_running_uid
        if uid is None:
            context, interpreted, amount = self._calculate(effect, invocation)
        else:
            if uid not in self.prepared:
                raise ValueError("Missing prepared native damage running effect")
            context, interpreted, amount = self.prepared.pop(uid)
        modifier = self.final_modifiers.pop(uid, None)
        runner = self.runner_modifiers.pop(uid, None)
        if amount is None:
            return False
        if uid is None:
            uid = self.allocate_uid()
        if runner is None:
            from .combat_trigger_value_modifier import NativeRunnerAmount

            runner = NativeRunnerAmount(uid, effect["effect_class"], rng=self.rng)
        runner.set_calculated(amount)
        bind_runner_target(runner, invocation)
        invocation = runner_target_invocation(runner, invocation)
        if callable(getattr(self, "calculated_clone_gate", None)):
            from .combat_source_split import bind_calculated_damage_clone

            invocation = replace(invocation, native_running_uid=uid)
            if not interpreted.get("native_no_resources"):
                bind_calculated_damage_clone(
                    self, effect, invocation, context, interpreted, runner, modifier
                )
        if self.event_lifecycle is not None:
            link_scope = nullcontext()
            target = self.fight.actors.get(invocation.target_id)
            if (
                target is not None
                and target.hp == 1
                and context is not None
                and context.container_type == 11
                and invocation.native_trigger_context is None
                and invocation.native_value_scope is None
                and any(
                    state.reference == 4663 for state in target.state_ledger.entries
                )
            ):

                def recalculate(redirected):
                    nonlocal context, interpreted
                    result = self._calculate(
                        effect,
                        redirected,
                        additional_final=0 if modifier is None else modifier.value,
                        runner=runner,
                    )
                    next_context, next_interpreted, value = result
                    if next_context is None or value is None:
                        raise ValueError(
                            "Qualified linked damage needs ordinary eXt calculation"
                        )
                    # This scoped direct cast has no eVz calculation callback.
                    # _calculate then applies the original eVt transfer.
                    runner.set_calculated(value)
                    context, interpreted = next_context, next_interpreted

                link_scope = samarilion_damage_scope(
                    self.fight, invocation, runner, recalculate
                )
            with link_scope:
                self.event_lifecycle.phase(
                    effect,
                    invocation,
                    uid=uid,
                    final_modifier=modifier,
                    runner_modifier=runner,
                    value=amount,
                    channel=2,
                    blocked=False if context is None else context.blocked,
                    localization=(
                        "FRONT" if context is None else context.localization or "FRONT"
                    ),
                )
        amount = runner.value
        invocation = runner_target_invocation(runner, invocation)
        if interpreted.get("native_no_resources"):
            from .combat_area_damage_guard import (
                area_damage_has_no_resources,
                completed_wall_without_ko_pa,
            )

            valid = (
                completed_wall_without_ko_pa(self.fight, invocation.target_id)
                if interpreted.get("native_completed_wall")
                else area_damage_has_no_resources(self.fight, invocation.target_id)
            )
            if not valid:
                raise ValueError("Changed native partial PV damage resource authority")
            if "native_execution_mode" in effect:
                from .combat_native_timing_context import native_definition_timing

                if native_definition_timing(effect, invocation.level)["retained"]:
                    raise ValueError(
                        "Retained no-resource damage PV ownership is unaudited"
                    )
            # eXt.c calls mu(true): suppress PR notification, leave aSg/status
            # unchanged, and preserve the surrounding actual Qe L phases.
            runner.notification_suppressed = True
            runner.finish_application()
            if self.event_lifecycle is not None:
                for channel in (3, 4):
                    self.event_lifecycle.phase(
                        effect,
                        invocation,
                        uid=uid,
                        final_modifier=modifier,
                        runner_modifier=runner,
                        value=runner.value,
                        channel=channel,
                        blocked=False,
                        localization="FRONT",
                    )
            from .combat_runner_callbacks import notify_runner_value

            notify_runner_value(invocation, runner.value)
            return True
        from .combat_native_actor_lookup import native_actor

        source = native_damage_source(self.fight, invocation.caster_id)
        target = native_actor(self.fight, invocation.target_id)
        wall = (
            None
            if target is not None
            else _wall_target(self.fight, invocation.target_id)
        )
        if target is None and wall is None:
            raise ValueError("Missing native damage target PV")
        source_stats = _snapshot(source)
        target_stats = (
            wall["snapshot"]["stats"] if wall is not None else _snapshot(target)
        )
        target_hp = wall["snapshot"]["current_hp"] if wall is not None else target.hp
        result = plan_damage_consumption(
            amount,
            source,
            source_stats,
            target,
            target_stats,
            wall,
            target_hp,
            context,
            interpreted,
        )
        if getattr(self.fight, "rii_area_lesson_contract", None) is not None:
            from wakfu_server.achievements.rii_area_runtime import defer

            if defer(
                self.fight,
                action_id=self.action_id,
                source_id=source.id,
                target_id=invocation.target_id,
                effect_reference=invocation.reference,
                damage=result["value"],
                uid=uid,
                element=effect["effect_class"],
                cell=invocation.cell,
                base_uid=invocation.base_uid,
            ):
                # The cast transaction applies damage only after all four
                # authenticated impacts have been resolved successfully.
                result = plan_damage_consumption(
                    0,
                    source,
                    source_stats,
                    target,
                    target_stats,
                    wall,
                    target_hp,
                    replace(context, blocked=False),
                    {**interpreted, "bypass_armor_and_barrier": True},
                )
                runner.notification_suppressed = True
        if getattr(self.fight, "rii_element_lesson_contract", None) is not None:
            from wakfu_server.achievements.rii_element_contract import hit as lesson_hit

            lesson_damage = lesson_hit(
                self.fight,
                source_id=source.id,
                target_id=invocation.target_id,
                effect_reference=invocation.reference,
                damage=result["value"],
            )
            if lesson_damage is not None:
                # Only this owner-qualified tutorial target uses fixed damage:
                # 100 HP represents four verified turns, regardless of level.
                result = plan_damage_consumption(
                    lesson_damage,
                    source,
                    source_stats,
                    target,
                    target_stats,
                    wall,
                    target_hp,
                    replace(context, blocked=False),
                    {**interpreted, "bypass_armor_and_barrier": True},
                )
        if getattr(self.fight, "rii_distance_lesson_contract", None) is not None:
            from wakfu_server.achievements.rii_distance_contract import (
                hit as distance_hit,
            )

            distance_damage = distance_hit(
                self.fight,
                source_id=source.id,
                target_id=invocation.target_id,
                effect_reference=invocation.reference,
                damage=result["value"],
            )
            if distance_damage is not None:
                result = plan_damage_consumption(
                    distance_damage,
                    source,
                    source_stats,
                    target,
                    target_stats,
                    wall,
                    target_hp,
                    replace(context, blocked=False),
                    {**interpreted, "bypass_armor_and_barrier": True},
                )
                if distance_damage:
                    from wakfu_server.ecology_feedback import information
                    from wakfu_server.achievements.rii_distance_contract import hint

                    message = hint(self.fight.rii_distance_lesson_contract["hits"])
                    if message is not None:
                        self.packets.append(information(message))
        if getattr(self.fight, "rii_states_lesson_contract", None) is not None:
            from wakfu_server.achievements.rii_states_contract import (
                announce,
                hit as states_hit,
            )

            contract = self.fight.rii_states_lesson_contract
            previous = contract.get("hits")
            states_damage = states_hit(
                self.fight,
                source_id=source.id,
                target_id=invocation.target_id,
                effect_reference=invocation.reference,
                damage=result["value"],
            )
            if states_damage is not None:
                result = plan_damage_consumption(
                    states_damage,
                    source,
                    source_stats,
                    target,
                    target_stats,
                    wall,
                    target_hp,
                    replace(context, blocked=False),
                    {**interpreted, "bypass_armor_and_barrier": True},
                )
                if states_damage and previous in (0, 1):
                    from .combat_tactical_markers import _marker_packet

                    marker = contract["green" if previous == 0 else "red"]
                    self.packets.append(
                        _marker_packet(
                            self.fight.id, marker, contract["owner"], previous, False
                        )
                    )
                    announce(self.fight, self.packets, action_id=self.action_id)
        los_damage = None
        if getattr(self.fight, "rii_los_lesson_contract", None) is not None:
            from wakfu_server.achievements.rii_los_encounter import hit as los_hit

            los_damage = los_hit(
                self.fight,
                source_id=source.id,
                target_id=invocation.target_id,
                effect_reference=invocation.reference,
                damage=result["value"],
                actor_authority=getattr(self, "rii_los_actor_authority", None),
                spell_id=getattr(self, "rii_los_spell_id", None),
            )
            if los_damage is not None:
                result = plan_damage_consumption(
                    los_damage,
                    source,
                    source_stats,
                    target,
                    target_stats,
                    wall,
                    target_hp,
                    replace(context, blocked=False),
                    {**interpreted, "bypass_armor_and_barrier": True},
                )
        pending_retained = None
        from .combat_native_timing_context import native_definition_timing

        # eXt inherits eZR.Ty and Qe.bbR (no resource reversal). Retain the
        # applied runner, not a second damage application or a fabricated stat.
        if (
            "native_execution_mode" in effect
            and native_definition_timing(effect, invocation.level)["retained"]
        ):
            if self.retention is None:
                raise ValueError("Missing retained native damage owner")
            pending_retained = self.retention.begin_damage(
                effect,
                values,
                replace(invocation, native_running_uid=uid),
                initial_value=result["value"],
            )
        wire_reference = invocation.reference
        if pending_retained is None and wire_reference in (171290, 171291):
            # Only the already evaluated cvX (execute=false) uses the visual.
            from .combat_scene_area_states import pillar_damage_visual

            wire_reference = pillar_damage_visual(
                self.fight, invocation, effect["effect_class"]
            )
        packet = direct_damage(
            self.fight.id,
            self.action_id,
            uid=uid,
            generic_effect=wire_reference,
            element=effect["effect_class"],
            caster_id=source.id,
            target_id=invocation.target_id,
            damage=result["value"],
            cell=invocation.cell,
            base_uid=invocation.base_uid,
            armor_absorbed=result["armor_absorbed"],
            barrier_absorbed=result["barrier_absorbed"],
            retained_payload=(
                None
                if pending_retained is None
                else bytes.fromhex(pending_retained["payload"])
            ),
        )
        apply_damage_consumption(
            self.fight,
            source,
            target,
            wall,
            result,
            source_stats,
            target_stats,
            effect,
            invocation,
            uid,
            self.event_lifecycle,
        )
        runner.set_applied(result["value"])
        if not runner.notification_suppressed:
            self.packets.append((12613, packet))
        if los_damage:
            from wakfu_server.achievements.rii_los_encounter import move_one_rock

            move_one_rock(
                self.fight,
                self.packets,
                action_id=self.action_id,
                actor_authority=self.rii_los_actor_authority,
            )
        runner.finish_application()
        if (
            wall is not None
            and wall["row"]["native_area_contract"] == "fbd"
            and wall["row"]["native_wall_hp_current"] <= 0
        ):
            area_events = getattr(self.retention, "area_events", None)
            if not callable(getattr(area_events, "wall_death", None)):
                raise ValueError("Missing native Qq death delivery provider")
            area_events.wall_death(wall["row"], source.id)
        if (
            wall is not None
            and wall["row"]["native_area_contract"] == "faW"
            and wall["row"]["native_faw_hp_current"] <= 0
            and self.event_lifecycle is not None
        ):
            area_events = getattr(self.retention, "area_events", None)
            if not callable(getattr(area_events, "fake_fighter_death", None)):
                raise ValueError("Missing native HP-area death delivery provider")
            area_events.fake_fighter_death(
                wall["row"],
                source.id,
                death_delivery=lambda: self.event_lifecycle.area_death(
                    invocation.target_id,
                    effect=effect,
                    invocation=invocation,
                    uid=uid,
                    value=result["value"],
                ),
            )
        if wall is None and getattr(self.fight, "boss_score_profile", None) is not None:
            from wakfu_server.maps.boss_score_runtime import stage_damage

            stage_damage(
                self.fight,
                action_id=self.action_id,
                runner_uid=uid,
                source=source,
                target=target,
                result=result,
            )
        if self.event_lifecycle is not None:
            self.event_lifecycle.phase(
                effect,
                invocation,
                uid=uid,
                final_modifier=modifier,
                runner_modifier=runner,
                value=result["value"],
                channel=3,
                blocked=context.blocked,
                localization=context.localization or "FRONT",
            )
            self.event_lifecycle.phase(
                effect,
                invocation,
                uid=uid,
                final_modifier=modifier,
                runner_modifier=runner,
                value=result["value"],
                channel=4,
                blocked=context.blocked,
                localization=context.localization or "FRONT",
            )
        from .combat_runner_callbacks import notify_runner_value

        if pending_retained is not None:
            # Qe.d inserts the applied runner in Qf after its L3/L4 phases.
            # Store the exact eXt iN payload, including absorbed resources.
            pending_retained["payload"] = packet[19:].hex()
            self.retention.finish_group(pending_retained, notify=False)
        if context.critical and self.event_lifecycle is not None:
            from .combat_critical_hit_events import deliver_completed_critical_hit

            deliver_completed_critical_hit(
                self,
                effect,
                invocation,
                uid=uid,
                context=context,
                result=result,
            )
        notify_runner_value(invocation, runner.value)
        return True
