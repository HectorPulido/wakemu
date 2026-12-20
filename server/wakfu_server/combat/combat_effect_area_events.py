"""Explicit emulated-server Qq callbacks, separate from the fighter roster.

Native Qq mask routing/c(amP)/e(amP)/activation charges and PL(type3, UID)
are preserved. Executing installed child definitions is server policy: client
faZ callbacks are visual no-ops. Turn-start event10000 is an explicit
emulated-server policy supported by installed glyph descriptions; native Qs
creation does not emit it. Unknown event producers are rejected.
"""

from .combat_effect_dispatch import EffectInvocation
from .combat_effect_area_queries import _rows
from .combat_effect_area_geometry import contains_area_cell
from .combat_area_removal_masks import area_removal_masks, removal_mask_matches
from contextlib import contextmanager

SUPPORTED_AREA_EVENTS = frozenset({10000, 10001, 10002, 10006, 10008, 10011})


class NativeAreaEventRuntime:
    @property
    def dispatcher(self):
        from .combat_runtime_backrefs import resolved_owner

        return resolved_owner(self._dispatcher_owner)

    @dispatcher.setter
    def dispatcher(self, value):
        self._dispatcher_owner = value

    def __init__(
        self,
        fight,
        dispatcher,
        *,
        definitions,
        target_authority=None,
        area_affiliation=None,
    ):
        self.fight, self.dispatcher, self.definitions = fight, dispatcher, definitions
        self.target_authority = target_authority
        self.area_affiliation = area_affiliation
        self.microbot_network_changed = None
        self.microbot_rail_removed = None
        self.area_removed = None
        self.artifact_collected = None
        self.artifact_contact_eligible = None
        self._dying_area_uids = set()
        self._dead_wall_retirements = set()
        self._wall_retirement_depth = 0
        self._flushing_wall_retirements = False

    @contextmanager
    def wall_retirement_scope(self):
        """Wakemu policy: retire lethally completed walls after entry children.

        Native Qq death and Qs spatial removal are distinct recovered calls.
        Scheduling their join here is server policy, not a recovered client
        callsite. Nested roots retain their actual PV until the outer scope.
        """
        self._wall_retirement_depth += 1
        try:
            yield
        except BaseException:
            if self._wall_retirement_depth == 1:
                self._dead_wall_retirements.clear()
            raise
        else:
            if self._wall_retirement_depth == 1:
                self._flush_dead_walls()
        finally:
            self._wall_retirement_depth -= 1

    def _flush_dead_walls(self):
        if self._flushing_wall_retirements:
            return
        self._flushing_wall_retirements = True
        try:
            while self._dead_wall_retirements:
                uid = min(self._dead_wall_retirements)
                self._dead_wall_retirements.remove(uid)
                row = getattr(self.fight, "native_effect_areas", {}).get(uid)
                if row is None:
                    continue  # An actual removal mask already retired this PV.
                if (
                    row.get("native_area_contract") not in ("fbd", "faW")
                    or row.get("native_qq_bhi") is not True
                    or row.get("native_qq_guard_source") != "Qq.b"
                    or self._hp_area_current(row, self._definition(row)) != 0
                ):
                    raise ValueError("Changed lethally completed native wall authority")
                self.remove_parent(row)
        finally:
            self._flushing_wall_retirements = False

    def _hp_area_current(self, row, definition):
        if row.get("native_area_contract") == "fbd":
            from .combat_wall_area import verified_wall_constructor, wall_hp_state

            constructor = verified_wall_constructor(row, definition, fight=self.fight)
            return wall_hp_state(row, constructor)["current"]
        if row.get("native_area_contract") == "faW":
            from .combat_fake_fighter import verified_fake_fighter
            from .combat_fake_fighter_resources import fake_fighter_hp_state

            constructor = verified_fake_fighter(row, definition)
            if 1 not in constructor["characteristic_ids"]:
                raise ValueError("Native faW death requires actual HP authority")
            return fake_fighter_hp_state(row, definition)["current"]
        raise ValueError("Native HP-owning Qq death contract required")

    def wall_death(self, row, source_id):
        """Keep the existing fbd10014 completion contract unchanged."""
        if row.get("native_area_contract") != "fbd":
            raise ValueError("Native fbd death contract required")
        return self._complete_hp_area_death(row, source_id)

    def fake_fighter_death(self, row, source_id, *, death_delivery):
        """Consumer-backed local1033, followed by native faV/Qq completion."""
        if row.get("native_area_contract") != "faW" or not callable(death_delivery):
            raise ValueError("Native faW death requires its owned event delivery")
        return self._complete_hp_area_death(
            row, source_id, death_delivery=death_delivery
        )

    def _complete_hp_area_death(self, row, source_id, *, death_delivery=None):
        uid = row["uid"]
        if getattr(self.fight, "native_effect_areas", {}).get(uid) is not row:
            raise ValueError("Missing actual registered native HP-area death target")
        definition = self._definition(row)
        hp = self._hp_area_current(row, definition)
        completed = row.get("native_qq_bhi")
        if type(completed) is not bool or row.get("native_qq_guard_source") not in (
            "Qq.constructor",
            "Qq.b",
        ):
            raise ValueError("Missing native Qq completion-state authority")
        from .combat_native_actor_lookup import native_actor

        source = native_actor(self.fight, source_id)
        if source is None:
            from .combat_state_managers import registered_area_pv

            source = registered_area_pv(self.fight, source_id)
        if source is None:
            raise ValueError("Missing actual native HP-area death source")
        if hp > 0 or completed or uid in self._dying_area_uids:
            return False
        self._dying_area_uids.add(uid)
        try:
            from .combat_state_managers import selected_area_pv_scope

            with selected_area_pv_scope(self.fight, (uid,)):
                if death_delivery is not None:
                    death_delivery()
                self._deliver_event(row, definition, source, 10014)
                row["native_qq_bhi"] = True
                row["native_qq_guard_source"] = "Qq.b"
                if getattr(self.fight, "native_effect_areas", {}).get(uid) is row:
                    self._dead_wall_retirements.add(uid)
            return True
        finally:
            self._dying_area_uids.remove(uid)

    def _definition(self, row):
        definition = self.definitions.get(str(row["reference"]))
        if definition is None:
            raise ValueError("Missing installed effect-area prototype")
        if (
            definition.get("type") == "ARTIFACT"
            or row.get("native_area_contract") == "faM"
        ):
            from .combat_artifact_area import verify_artifact_area

            verify_artifact_area(row, definition)
        removal_masks = area_removal_masks(definition)
        if (
            "native_removal_masks" in row
            and frozenset(row["native_removal_masks"]) != removal_masks
        ):
            raise ValueError("Owned faV removal masks disagree with native prototype")
        # Qq stores native BitSets without an event-producer whitelist. A
        # subscription does not attest that the server can emit its event.
        # In particular, creation must preserve10016 without inventing a
        # callback; an actual Qe mask6 may deliver it through running_source.
        for name in ("entry_masks", "exit_masks"):
            masks = definition.get(name)
            if not isinstance(masks, (tuple, list)) or any(
                type(event) is not int or not 0 <= event < (1 << 31) for event in masks
            ):
                raise ValueError("Invalid installed native area BitSet masks")
        return definition

    def _requires_area_source(self, reference):
        """Preserve the actual Qq source for native owner selectors.

        Installed root groups whose immediate child requests fcE bit46 need
        the actual Qq source before that child can select its owner. Seed
        callback level operands are resolved separately by the844 getter.
        """
        effects = getattr(self.dispatcher, "effects", {})
        root = effects.get(str(reference), {})
        for identity in (reference, *root.get("children", ())):
            selector = effects.get(str(identity), {}).get("native_target_selector")
            if (
                isinstance(selector, dict)
                and selector.get("class") == "fcE"
                and type(selector.get("mask")) is int
                and selector["mask"] & (1 << 46)
            ):
                return True
        return False

    def _target_affiliation(self, target):
        """faV filters actual amO targets; its ebh never follows owner changes."""
        from .combat_effect_area_targets import NativeAreaTarget

        if isinstance(target, NativeAreaTarget):
            rows = getattr(self.fight, "native_effect_areas", {})
            row = rows.get(target.id)
            if row is None:
                raise ValueError("Missing actual native area activation target")
            if row.get("native_fight_affiliation_source") != "faV.j(PV).bcM":
                raise ValueError("Missing native area target captured affiliation")
            value = row.get("native_fight_affiliation")
        elif getattr(target, "native_is_amO", None) is False:
            return None
        elif getattr(target, "native_is_amO", None) is True:
            value = getattr(target, "native_fight_affiliation", None)
        else:
            provider = self.area_affiliation
            if (
                not callable(provider)
                or not callable(self.target_authority)
                or self.fight.actors.get(target.id) is not target
            ):
                raise ValueError("Missing native activation target amO authority")
            from .combat_runtime_adapter import NativeActorAuthority

            metadata = self.target_authority(self.fight, target)
            if not isinstance(metadata, NativeActorAuthority):
                raise ValueError("Missing native activation target amO type authority")
            targeting = metadata.targeting
            is_amO = targeting.get("is_amO")
            if type(is_amO) is not bool:
                raise ValueError("Missing native activation target amO type authority")
            if not is_amO:
                return None
            # faV.j's existing producer copies bcM only for actual eGj.
            # Other amO kinds need their own explicit affiliation producer.
            if targeting.get("is_eGj") is not True:
                raise ValueError("Missing non-fighter amO activation bcM authority")
            value = provider(self.fight, target.id)
        if type(value) is not int or not -128 <= value <= 127:
            raise ValueError("Missing native activation target bcM authority")
        return value

    def _root_invocation(self, row, reference, target, *, trigger=None):
        border = row.get("native_area_contract") == "faP"
        environment = row.get("native_environment_source") is not None
        removal_center = self._reviewed_hp_removal_center(row, target)
        return EffectInvocation(
            reference,
            row["level"],
            # fbc roots select SELF (the trap) or its Qq owner.
            # Starting with the owner fighter makes SELF push that
            # fighter and prevents Qq-owner selectors from matching.
            (
                row["uid"]
                if border
                or environment
                or row.get("native_area_contract") == "fbc"
                or self._requires_area_source(reference)
                else row["owner_id"]
            ),
            None if target is None or removal_center else target.id,
            (
                tuple(row["cell"])
                if row.get("native_area_contract") == "fbc"
                else tuple(target.position)
            ),
            native_retained_container=dict(
                present=True,
                type=3,
                id=row["uid"],
                level=row["level"],
                is_spell=False,
                protected=None,
                native_kind="effect_area",
            ),
            # The border callback owns an actual amP recipient;
            # preserve it instead of selecting another PV at the
            # same QI-minimum cell (including the border itself).
            # faM.c(amP) supplies this actual recipient, not every PV
            # sharing its cell (notably a carried actor and its carrier).
            # Native aZX/cym still decide whether the root reselects.
            native_explicit_target=(
                not removal_center
                and (border or environment or row.get("native_area_contract") == "faM")
            ),
            native_trigger_context=trigger,
        )

    def _reviewed_hp_removal_center(self, row, target):
        """Reviewed scene death publisher supplies the actual dead area's center.

        Its original appliers retain their area selection and breed criteria.
        This is not an original serialized server death-to-recipient binding.
        """
        from .combat_neutral_faw_hp import REMOVAL_SCHEMA

        return (
            row.get("native_qq_bhi") is True
            and target is not None
            and target.id == row.get("uid")
            and any(
                source.get("uid") == row.get("uid")
                and source.get("neutral_faw_constructor", {}).get("schema")
                == REMOVAL_SCHEMA
                for source in getattr(
                    self.fight, "native_environment_glyph_constructors", ()
                )
            )
        )

    def _artifact_criterion_probe(self, row, definition, target):
        """Inspect original grant root criteria without executing or charging Qq."""
        from .combat_effect_dispatch import evaluate_condition

        grants = []
        for reference in definition["effect_ids"]:
            effect = self.dispatcher.effects.get(str(reference))
            if effect is None:
                raise ValueError("Missing original artifact root definition")
            if effect["effect_class"] == 843:
                continue
            invocation = self._root_invocation(row, reference, target)
            criteria = effect["criteria"]
            context = (
                None
                if not criteria.strip()
                else self.dispatcher.condition_context(invocation)
            )
            grants.append(evaluate_condition(criteria, context))
        return bool(grants) and any(grants)

    def _activate(
        self,
        row,
        definition,
        target,
        *,
        trigger=None,
        allow_ally_contact=False,
        artifact_origin=None,
    ):
        from .combat_observation_scope import area_is_unobserved

        if area_is_unobserved(row["uid"]):
            return False
        if row.get("executing"):
            return False
        if artifact_origin is not None:
            from .combat_artifact_assignment import prior_activation
            from .combat_artifact_area import verify_artifact_area

            verify_artifact_area(row, definition)
            if target is None or artifact_origin not in ("contact", "assignment"):
                raise ValueError("Actual native artifact activation origin required")
            if prior_activation(self.fight, row, target.id, artifact_origin):
                return False
        if definition["type"] == "SIMPLE":
            from .combat_simple_area import verified_simple_area

            verified_simple_area(row, definition)
            if target is None or self.fight.actors.get(row["owner_id"]) is not target:
                return False  # fbb.e compares the actual owner PV identity.
        if definition["type"] == "TRAP":
            from .combat_trap_area import verified_trap_characteristics

            verified_trap_characteristics(row, definition)
        if definition["type"] == "WALL":
            from .combat_wall_area import verified_wall_constructor

            verified_wall_constructor(row, definition, fight=self.fight)
            return False  # Actual fbd.e(amP) is false, before charge handling.
        if definition["type"] == "FAKE_FIGHTER":
            from .combat_fake_fighter import verified_fake_fighter

            constructor = verified_fake_fighter(row, definition)
            own = target is not None and target.id == row["owner_id"]
            if not constructor["owner_activation" if own else "other_activation"]:
                return False  # faW.e compares actual target identity with bgZ.
        if definition["type"] == "HOUR" and (
            target is None or target.id != row["owner_id"]
        ):
            return False  # Original faZ.e(amP) compares the actual owner.
        from .combat_area_property import area_properties

        if target is not None and 1 in area_properties(row, definition):
            affiliation = self._target_affiliation(target)
            if affiliation is not None:
                captured = row.get("native_fight_affiliation")
                if (
                    type(captured) is not int
                    or not -128 <= captured <= 127
                    or row.get("native_fight_affiliation_source") != "faV.j(PV).bcM"
                ):
                    raise ValueError(
                        "Missing native area captured activation affiliation"
                    )
                if captured == affiliation:
                    from .combat_area_contact_policy import (
                        permits_ally_contact_consumption,
                    )

                    if not allow_ally_contact or not permits_ally_contact_consumption(
                        row, definition, getattr(self.dispatcher, "effects", {})
                    ):
                        return False
        remaining = row["remaining_activations"]
        if remaining == 0:
            return False
        if remaining > 0 and definition["type"] != "HOUR":
            # Qq.a decrements only !bcv(); native faZ.bcv is always true.
            row["remaining_activations"] -= 1
        if definition["type"] == "SIMPLE":
            # Qq.a has consumed the charge; fbb.c(amP) is always null.
            # bcW.a(x,y,z,Qe) is also empty: no child effects are executed.
            self._complete_q_if_exhausted(row)
            return True
        if target is None and row.get("native_area_contract") != "fbc":
            # faY.e(null) true, faY.c(null) null: consumes a finite charge but
            # supplies no coordinates to execute child definitions.
            self._complete_q_if_exhausted(row)
            return True
        border = row.get("native_area_contract") == "faP"
        environment = row.get("native_environment_source") is not None
        if environment:
            from .combat_environment_glyphs import verify_environment_glyph

            verify_environment_glyph(self.fight, row)
        if border:
            from .combat_battleground_border import SOURCE

            if (
                row.get("owner_id") is not None
                or row.get("native_border_source") != SOURCE
            ):
                raise ValueError("Missing native faP null-owner constructor")
        elif not environment and row["owner_id"] not in self.fight.actors:
            from .combat_state_managers import registered_fake_fighter_manager

            # A registered faW can create its own glyphs. Preserve the actual
            # owner as caster, including its state ledger and affiliation.
            if row["owner_id"] == row["uid"] or not registered_fake_fighter_manager(
                self.fight, row["owner_id"]
            ):
                raise ValueError("Missing registered area owner")
        previous_executing = row.get("executing", False)
        row["executing"] = True
        try:
            self.dispatcher.native_retention.synchronize()
            before = set(self.fight.native_retained_records)
            outcomes = []
            artifact_applied = False
            before_states = None
            if artifact_origin is not None:
                from .combat_artifact_assignment import state_observations

                before_states = state_observations(self.fight)
            order_batch = None
            if getattr(self.fight, "native_order_trial", None) is not None:
                from .native_order_trial_events import begin_area_batch

                order_batch = begin_area_batch(self.fight, row, target)
            for reference in definition["effect_ids"]:
                invocation = self._root_invocation(
                    row, reference, target, trigger=trigger
                )
                if artifact_origin is not None:
                    effect = self.dispatcher.effects.get(str(reference))
                    if effect is None:
                        raise ValueError("Missing original artifact activation root")
                    if effect["effect_class"] == 843:
                        from dataclasses import replace

                        selector = effect.get("native_target_selector", {})
                        if (
                            selector.get("class") != "fcE"
                            or type(selector.get("mask")) is not int
                            or not selector["mask"] & (1 << 51)
                        ):
                            raise ValueError(
                                "Artifact retirement lacks original Qq selector"
                            )
                        # Reconstructed faM2243 producer supplies its actual
                        # parent Qq. eYc.c's explicit-Qq branch preserves
                        # its reference/bcF guards and native Qs retirement;
                        # collector/recipient coordinates do not establish Qq identity.
                        invocation = replace(
                            invocation,
                            target_id=row["uid"],
                            cell=tuple(row["cell"]),
                            native_explicit_target=True,
                        )
                outcomes.append(self.dispatcher.execute(invocation))
                if artifact_origin is not None and outcomes[-1]:
                    effect = self.dispatcher.effects.get(str(reference))
                    if effect is None:
                        raise ValueError("Missing original artifact effect definition")
                    # Native843 only retires Qq; its success is not a grant.
                    artifact_applied |= effect["effect_class"] != 843
            if order_batch is not None:
                from .native_order_trial_events import finish_area_batch

                finish_area_batch(self.dispatcher, row, target, order_batch)
        finally:
            row["executing"] = previous_executing
            from .combat_state_managers import prune_retired_state_managers

            prune_retired_state_managers(self.fight)
        self.dispatcher.native_retention.synchronize()
        new = set(self.fight.native_retained_records) - before
        children = row.setdefault("child_effect_uids", {})
        for uid in new:
            record = self.fight.native_retained_records[uid]
            if (
                record.get("container_kind") != "effect_area"
                or record.get("container_id") != row["uid"]
            ):
                continue  # Reactive fyW/fyG children do not belong to this Qq PL.
            manager = record["manager_id"]
            key = str(manager)
            children[key] = sorted(set(children.get(key, ())) | {uid})
        if row.get("native_area_contract") == "fbc":
            from .combat_trap_area import retire_exhausted_trap

            retire_exhausted_trap(self.fight, row, callbacks=self)
        else:
            self._complete_q_if_exhausted(row)
        if artifact_origin is not None:
            from .combat_artifact_assignment import complete_activation

            complete_activation(
                self,
                row,
                definition,
                target,
                origin=artifact_origin,
                successful=artifact_applied,
                before_states=before_states,
            )
        return True

    def artifact_assignment_eligible(self, area_uid, recipient_id):
        from .combat_artifact_assignment import artifact_assignment_eligible

        return artifact_assignment_eligible(self, area_uid, recipient_id)

    def assign_artifact(self, area_uid, recipient_id):
        """Invoke the original faM consumer for a separately authorized assignment."""
        from .combat_artifact_assignment import assign_artifact

        return assign_artifact(self, area_uid, recipient_id)

    def _complete_q_if_exhausted(self, row):
        """Retire a successfully completed finite Qq from the server Qs set.

        The client callback marks Qq.bhi after activation, but client Qs keeps
        that object for its own lifecycle. Wakemu must also stop selecting a
        spent finite area as a live server query target. Use the ordinary Qs
        removal callback only after children and retention bookkeeping finish.
        Traps, hours, and walls retain their distinct lifecycle contracts.
        """
        contract = row.get("native_area_contract")
        if contract in ("fbc", "faZ", "fbd"):
            return False
        if row.get("remaining_activations") != 0:
            return False
        if row.get("native_qq_bhi") is True:
            return False
        if (
            row.get("native_qq_bhi") is not False
            or row.get("native_qq_guard_source") != "Qq.constructor"
        ):
            raise ValueError("Missing native Qq completion-state authority")
        row["native_qq_bhi"] = True
        row["native_qq_guard_source"] = "Qq.b"
        from .combat_effect_area import remove_owned_hour_area

        remove_owned_hour_area(self.fight, row["uid"], callbacks=self)
        return True

    def _exit(self, row, target):
        # faV.g: target Qf removes effects whose PL is this area. Recorded
        # roots/descendants are owned by this exact UID, never by prototype.
        if row.get("native_area_contract") in ("fbc", "faM"):
            # Actual fbc.n(amP) and faM.d(amP) supply no exit recipients.
            return False
        if row.get("native_area_contract") == "fbd":
            from .combat_effect_area import native_effect_areas
            from .combat_wall_area import verified_wall_constructor

            verified_wall_constructor(
                row, native_effect_areas()[str(row["reference"])], fight=self.fight
            )
            return False  # fbd.d/n supplies its actual empty recipient list.
        if row.get("native_area_contract") in ("faZ", "faW"):
            # faZ.d(amP) always returns the actual owner, including null/other.
            target = self.fight.actors.get(row["owner_id"])
            if target is None:
                raise ValueError("Missing native HOUR cleanup owner")
        children = row.get("child_effect_uids", {})
        uids = children.get(str(target.id), ())
        live = [uid for uid in uids if uid in self.fight.native_retained_records]
        if live:
            retention = self.dispatcher.native_retention
            from .combat_retained_runtime import remove_now

            removal_provider = retention.removal
            remove_now(retention, retention.view(), live, _provider=removal_provider)
            retention.synchronize()
        children.pop(str(target.id), None)
        return bool(live)

    def _remove_on_masks(self, row, definition, event_ids):
        """faV.a calls Qq callbacks first, then rLR -> Qf.q or Qs.b."""
        if not removal_mask_matches(definition, event_ids):
            return False
        return self.remove_parent(row)

    def remove_parent(self, row):
        """Unapply an owned area's actual runner, including its client removal."""
        if "effect_uid" not in row:
            from .combat_environment_glyphs import verify_environment_glyph
            from .combat_effect_area import remove_owned_hour_area

            # Initial scene Qq objects have a genuine fec/fbm constructor,
            # not an eYQ parent. Retire that actual Qs member directly after
            # validating its declared native constructor; never invent a runner.
            if (
                row.get("native_environment_source") is None
                or self.fight.native_effect_areas.get(row.get("uid")) is not row
            ):
                raise ValueError("Missing initial native area removal authority")
            verify_environment_glyph(self.fight, row)
            from .combat_state_managers import registered_area_pv

            target = registered_area_pv(self.fight, row["uid"])
            removal_target = (
                row["uid"] if self._reviewed_hp_removal_center(row, target) else None
            )
            remove_owned_hour_area(
                self.fight,
                row["uid"],
                callbacks=self,
                removal_target_id=removal_target,
            )
            return True
        uid = row["effect_uid"]
        owned = getattr(self.fight, "native_owned_area_effects", {})
        if uid in owned:
            if owned[uid].get("removing"):
                return False  # Qf.q is already unapplying this parent.
            retention = self.dispatcher.native_retention
            retention.synchronize()
            if uid not in self.fight.native_retained_records:
                raise ValueError("Missing actual faV parent eYQ in Qf")
            from .combat_retained_runtime import remove_now

            removal_provider = retention.removal
            remove_now(retention, retention.view(), (uid,), _provider=removal_provider)
            retention.synchronize()
        else:
            from .combat_effect_area import remove_owned_hour_area

            remove_owned_hour_area(self.fight, row["uid"], callbacks=self)
        return True

    def event(
        self, event_id, target_id, *, area_uid=None, from_cell=None, to_cell=None
    ):
        if event_id not in SUPPORTED_AREA_EVENTS:
            raise ValueError(f"Unknown native effect-area event producer: {event_id}")
        target = self.fight.actors.get(target_id)
        if target is None:
            raise ValueError("Missing native area-event target")
        result = []
        for row in tuple(_rows(self.fight)):
            if area_uid is not None and row["uid"] != area_uid:
                continue
            definition = self._definition(row)
            if (
                row.get("native_area_contract") == "faN"
                and target.id == row["owner_id"]
                and event_id in (10001, 10002)
            ):
                continue  # Native faN suppresses its owner's movement entry/exit.
            before = contains_area_cell(row, from_cell)
            after = contains_area_cell(
                row, target.position if to_cell is None else to_cell
            )
            if event_id == 10001 and (before or not after):
                continue
            if event_id == 10002 and (not before or after):
                continue
            if event_id == 10008 and not (before and after):
                continue
            if event_id in (10000, 10006, 10008) and not after:
                continue
            result.extend(self._deliver_event(row, definition, target, event_id))
        return tuple(result)

    def _deliver_event(
        self,
        row,
        definition,
        target,
        event_id,
        *,
        movement_contact=False,
        artifact_origin=None,
    ):
        from .combat_observation_scope import area_is_unobserved

        if area_is_unobserved(row["uid"]):
            return ()
        from .combat_scene_boundary_failure import prepare_contact, settle_contact

        boundary_contact = prepare_contact(self.fight, row, target, event_id)
        if artifact_origin == "contact" and self.artifact_contact_eligible is not None:
            if not callable(self.artifact_contact_eligible) or target is None:
                raise ValueError("Invalid artifact contact admission callback")
            eligible = self.artifact_contact_eligible(
                area_row=row,
                actor_id=target.id,
                criterion_probe=lambda: self._artifact_criterion_probe(
                    row, definition, target
                ),
            )
            if type(eligible) is not bool:
                raise ValueError("Explicit artifact contact admission required")
            if not eligible:
                return ()
        if row.get("native_area_contract") == "fbc":
            from .combat_trap_area import trap_owner_movement_allowed

            current = self.fight.current
            if not trap_owner_movement_allowed(
                row,
                definition,
                target_id=target.id,
                current_id=None if current is None else current.id,
                event_ids=(event_id,),
            ):
                return ()
        if (
            row.get("native_area_contract") == "faN"
            and target.id == row["owner_id"]
            and event_id in (10001, 10002)
        ):
            return ()  # faN suppresses its owner's entire movement delivery.
        result = []
        if event_id in definition["entry_masks"]:
            from .combat_area_contact_policy import permits_ally_contact_consumption

            contact = (
                movement_contact
                and event_id == 10001
                and permits_ally_contact_consumption(
                    row, definition, getattr(self.dispatcher, "effects", {})
                )
            )
            if artifact_origin is not None:
                if event_id != 2243:
                    raise ValueError("Artifact origin requires its native2243 event")
                result.append(
                    self._activate(
                        row, definition, target, artifact_origin=artifact_origin
                    )
                )
            else:
                result.append(
                    self._activate(row, definition, target, allow_ally_contact=True)
                    if contact
                    else self._activate(row, definition, target)
                )
        if event_id in definition["exit_masks"]:
            result.append(self._exit(row, target))
        if removal_mask_matches(definition, (event_id,)):
            result.append(self._remove_on_masks(row, definition, (event_id,)))
        settle_contact(self.fight, boundary_contact)
        return tuple(result)

    def created(self, row):
        """Register only: native Qs.a -> Qq.bcH does not activate glyphs."""
        self._definition(row)
        if row.get("native_faw_constructor", {}).get("kind") == 4:
            if callable(self.microbot_network_changed):
                self.microbot_network_changed(row["owner_id"])
        return ()

    def turn_start(self, target_id):
        """Server policy: glyphs activate at turn start (content.67.234).

        Event10000 mapping is inferred from installed glyph entry masks, not
        claimed to be a producer recovered from the unavailable server code.
        """
        current = self.fight.current
        if self.fight.phase != "active" or current is None or current.id != target_id:
            raise ValueError(
                "Effect-area turn start requires the current active fighter"
            )
        return self.event(10000, target_id)

    def movement(self, target_id, *, from_cell, to_cell):
        """Deliver the shared frozen Qs movement contract in native order."""
        from .combat_area_event_contracts import (
            deliver_area_movement,
            plan_area_movement,
        )

        target = self.fight.actors.get(target_id)
        if target is None:
            raise ValueError("Missing native area-event target")
        rows = _rows(self.fight)
        plan = plan_area_movement(
            rows,
            self._definition,
            target,
            from_cell=from_cell,
            to_cell=to_cell,
        )
        # The original texts specify walking onto an artifact to collect it,
        # and its original Qq subscribes to2243. The server producer callsite
        # is unavailable: this explicit Wakemu join preserves the original
        # faM consumer and children, rather than aliasing2243 to10001 globally.
        # Capture actual Qq objects before any callback can mutate Qs.
        from .combat_effect_area_geometry import contains_area_actor

        artifact_entries = tuple(
            (row, self._definition(row))
            for row in rows
            if row.get("native_area_contract") == "faM"
            and not contains_area_cell(row, from_cell)
            and contains_area_actor(row, to_cell, target.physical_radius)
        )
        results = deliver_area_movement(
            plan,
            target,
            lambda row, definition, entrant, event_id: self._deliver_event(
                row, definition, entrant, event_id, movement_contact=True
            ),
        )
        if not artifact_entries:
            return results
        return results + (
            tuple(
                outcome
                for row, definition in artifact_entries
                for outcome in self._deliver_event(
                    row, definition, target, 2243, artifact_origin="contact"
                )
            ),
        )

    def removed(self, row, *, target_id=None):
        """Qs unregisters first, then faV entry/exit and rLR event10011."""
        definition = self._definition(row)
        from .combat_microbot_rails import SOURCE as RAIL_SOURCE

        if callable(self.area_removed):
            self.area_removed(row["uid"])
        elif row.get("native_microbot_rail_source") == RAIL_SOURCE:
            if not callable(self.microbot_rail_removed):
                raise ValueError("Missing native rail retirement delivery provider")
            self.microbot_rail_removed(row["uid"])
        result = []
        target = None if target_id is None else self.fight.actors.get(target_id)
        if target_id is not None and target is None:
            from .combat_state_managers import registered_area_pv

            target = registered_area_pv(self.fight, target_id)
        if target_id is not None and target is None:
            raise ValueError("Missing actual Qs removal-event target")
        if 10011 in definition["entry_masks"]:
            result.append(self._activate(row, definition, target))
        if 10011 in definition["exit_masks"]:
            if definition["type"] == "HOUR":
                owner = self.fight.actors.get(row["owner_id"])
                if owner is None:
                    raise ValueError("Missing native HOUR cleanup owner")
                result.append(self._exit(row, owner))
            elif target is not None:
                result.append(self._exit(row, target))
            else:
                for key in tuple(row.get("child_effect_uids", {})):
                    target = self.fight.actors.get(int(key))
                    if target is None:
                        raise ValueError("Missing owned area cleanup manager")
                    result.append(self._exit(row, target))
        if removal_mask_matches(definition, (10011,)):
            result.append(self._remove_on_masks(row, definition, (10011,)))
        if row.get("native_faw_constructor", {}).get("kind") == 4:
            if callable(self.microbot_network_changed):
                self.microbot_network_changed(row["owner_id"])
        return tuple(result)

    def running_source(
        self,
        effect,
        invocation,
        *,
        uid,
        value,
        channel,
        source=None,
        area_row=None,
        qf_delivered=False,
    ):
        """Qq.a(BitSet,Qe,byte): native recipient channel1 uses Qe.bbb caster.

        Only an actual Qq target receives this route. Definition mask6 is the
        producer, not a server-inferred event ID. Other channels still visit Qf
        first; nonempty area subscriptions require their clone authority.
        """
        row = (
            self.fight.native_effect_areas.get(invocation.target_id)
            if area_row is None
            else area_row
        )
        if row is None:
            raise ValueError("Missing native Qq source recipient")
        if row.get("uid") != invocation.target_id:
            raise ValueError("Native Qq source recipient identity mismatch")
        if not qf_delivered and any(
            record.get("manager_id") == row["uid"]
            for record in self.fight.native_owned_group_effects.values()
        ):
            raise ValueError("Native Qq subscriber clone authority is unaudited")
        if channel != 1:
            return ()
        event_ids = (
            set(effect["target_masks"][6] or ())
            if source is None
            else set(source.event_ids)
        )
        definition = self._definition(row)
        enter = bool(event_ids.intersection(definition["entry_masks"]))
        exit = bool(event_ids.intersection(definition["exit_masks"]))
        remove = removal_mask_matches(definition, event_ids)
        if not enter and not exit and not remove:
            return ()
        target = self.fight.actors.get(invocation.caster_id)
        if row.get("native_area_contract") == "fbc":
            from .combat_trap_area import trap_owner_movement_allowed

            current = self.fight.current
            if not trap_owner_movement_allowed(
                row,
                definition,
                target_id=None if target is None else target.id,
                current_id=None if current is None else current.id,
                event_ids=event_ids,
            ):
                return ()
        if (
            row.get("native_area_contract") == "faN"
            and target is not None
            and target.id == row["owner_id"]
            and event_ids.intersection((10001, 10002))
        ):
            return ()  # faN's BitSet override skips the entire own movement delivery.
        if target is None:
            raise ValueError("Missing actual Qe.bbb area source caster")
        from dataclasses import asdict
        from .combat_event_replay import NativeEventSource
        from .combat_trigger_identifiers import source_identifiers

        retention = self.dispatcher.native_retention
        if source is not None:
            source.validate()
            if (
                source.uid != uid
                or source.value != value
                or source.channel != channel
                or source.manager_actor_id != row["uid"]
                or source.caster_id != invocation.caster_id
                or source.target_id != invocation.target_id
            ):
                raise ValueError("Mismatched actual Qq running source")
        else:
            source = NativeEventSource(
                uid,
                invocation.reference,
                value,
                invocation.caster_id,
                invocation.target_id,
                tuple(invocation.cell),
                tuple(sorted(event_ids)),
                channel,
                row["uid"],
                source_parent_uid=(
                    None
                    if invocation.native_trigger_context is None
                    else invocation.native_trigger_context["uid"]
                ),
                suppresses_level_one=retention.definition(effect, invocation)[
                    "event_suppresses_level_one"
                ]
                or 5 in effect["native_effect_flags"],
                suppresses_all=6 in effect["native_effect_flags"],
                suppressed=False,
                native_events_verified=True,
                **source_identifiers(retention, effect, invocation),
            )
        source.validate()
        result = []
        if enter:
            result.append(
                self._activate(row, definition, target, trigger=asdict(source))
            )
        if exit:
            result.append(self._exit(row, target))
        if remove:
            result.append(self._remove_on_masks(row, definition, event_ids))
        return tuple(result)
