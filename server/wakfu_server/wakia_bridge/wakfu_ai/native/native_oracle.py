"""Generic world-native query SDK owned by World.

It contains transaction orchestration, not spell formulas or AI policy. Native
handlers, ownership, targeting, timers and packet codecs remain authoritative.
The stable world shim supplies the encounter and complete authority maps once.
"""

from ..native.native_control import (
    effective_server_controlled,
    effective_input_owner,
    trap_hidden_from,
)
from copy import deepcopy
import hashlib
import inspect
import json
import os
import random
import struct
from wakfu_server.combat_input_observation import observe_rng

from ..context.native_context import encode, encode_bytes
from .native_stats import NativeStats
from .native_actor_source import registered_source
from .native_deadline import check
from ..context.native_fingerprint import fingerprint as complete_fingerprint
from ..planning.feature_values import validate_features


class NativeOracle:
    def __init__(
        self,
        runtime,
        *,
        characters,
        monsters,
        decks,
        excluded_decks,
        viewer_id,
        flags,
        outcome_features=None,
    ):
        self.runtime = runtime
        self.characters = deepcopy(characters)
        self.monsters = deepcopy(monsters)
        from wakfu_server.combat_companions import (
            registered_companion_ids,
            registered_source,
        )

        self.companions = {}
        for identity in registered_companion_ids(runtime.fight):
            actor = runtime.fight.actors[identity]
            source = runtime.fight.native_companion_sources[str(identity)]
            if (
                registered_source(runtime.fight, actor, source) is None
                or type(source.get("native_actor_type")) is not int
                or source["native_actor_type"] != 5
                or source.get("level") != actor.effective_level
                or getattr(actor, "native_companion_source", None) != source
            ):
                raise ValueError("Missing complete native companion authority")
            self.companions[identity] = deepcopy(source)
        self.decks = deepcopy(decks)
        self.excluded_decks = deepcopy(excluded_decks)
        self.viewer_id = viewer_id
        self.flags = deepcopy(flags)
        if outcome_features is not None and not callable(outcome_features):
            raise ValueError("Native outcome feature provider must be callable")
        self.outcome_features_provider = outcome_features
        if set(self.characters) != set(self.decks) or set(self.characters) != set(
            self.excluded_decks
        ):
            raise ValueError("Missing complete character/deck authority")
        if viewer_id not in self.characters:
            raise ValueError("Missing native viewer authority")
        registrations = getattr(runtime.fight, "native_summon_registrations", {})
        ordinary = set(runtime.fight.actors) - set(registrations)
        if set(self.companions) & (
            set(self.characters) | set(self.monsters)
        ) or ordinary != set(self.characters) | set(self.monsters) | set(
            self.companions
        ):
            raise ValueError("Incomplete encounter actor authority")
        for identity, actor in runtime.fight.actors.items():
            if identity in registrations:
                continue
            if identity in self.companions:
                source = self.companions[identity]
                owner = self.characters.get(source["owner_character_id"])
                if owner is None or owner.get("account_id") != source["account_id"]:
                    raise ValueError("Companion lacks its actual human owner authority")
                continue
            source = (
                self.characters.get(identity)
                if actor.controlled
                else self.monsters.get(identity)
            )
            if source is None or source.get("id") != identity:
                raise ValueError("Native actor kind/source mismatch")

    def authorities(self, runtime=None):
        authorities = dict(
            characters=self.characters,
            monsters=self.monsters,
            decks=self.decks,
            excludedDecks=self.excluded_decks,
            viewerId=self.viewer_id,
            registrations=getattr(
                (runtime or self.runtime).fight, "native_summon_registrations", {}
            ),
        )
        if self.companions:
            authorities["companions"] = self.companions
        if self.outcome_features_provider is not None:
            provider = self.outcome_features_provider
            if inspect.isroutine(provider):
                # Routine descriptors are intentionally not executed or
                # introspected by NativeGraph. Include their bound owner and
                # data parameters explicitly so configured provider context is
                # part of the complete source identity as well.
                authority = {
                    "callable": provider,
                    "owner": getattr(provider, "__self__", None),
                    "defaults": getattr(provider, "__defaults__", None),
                    "kwdefaults": getattr(provider, "__kwdefaults__", None),
                }
                closure = getattr(provider, "__closure__", None)
                if closure:
                    try:
                        authority["closure"] = tuple(
                            cell.cell_contents for cell in closure
                        )
                    except ValueError as error:
                        raise ValueError(
                            "Outcome feature provider has an empty closure cell"
                        ) from error
                authorities["outcomeFeaturesProvider"] = authority
            else:
                authorities["outcomeFeaturesProvider"] = provider
        return authorities

    def outcome_features(self, runtime):
        """Measure an isolated full runtime and reject any provider mutation."""
        provider = self.outcome_features_provider
        actor = runtime.fight.current
        builtin = {}
        if actor is not None and actor.hp > 0 and not actor.controlled:
            from wakfu_server.combat_ai_state_progress import progress
            from wakfu_server.combat_native_spell_casting import catalog

            amount = progress(actor, self.owned_spells(runtime.fight), catalog())
            # Zero is a measured baseline. Omitting it makes the search treat
            # later preparation as an unavailable feature rather than a gain.
            builtin["owned_state_progress"] = amount
        if provider is None:
            return builtin or None
        check()
        live_source = self._complete_fingerprint(runtime)
        private = deepcopy(runtime)
        private_source = self._complete_fingerprint(private)
        try:
            measurements = provider(private)
        except BaseException:
            if self._complete_fingerprint(runtime) != live_source:
                raise ValueError(
                    "Native source changed while measuring outcome features"
                )
            if self._complete_fingerprint(private) != private_source:
                raise ValueError(
                    "Outcome feature provider mutated its runtime snapshot"
                )
            check()
            raise
        if self._complete_fingerprint(private) != private_source:
            raise ValueError("Outcome feature provider mutated its runtime snapshot")
        if self._complete_fingerprint(runtime) != live_source:
            raise ValueError("Native source changed while measuring outcome features")
        checked = validate_features(measurements, "native outcome features", 1e9)
        if "owned_state_progress" in checked:
            raise ValueError("Custom provider overrides native owned-state progress")
        checked.update(builtin)
        check()
        return checked

    def unobserved_areas(self, runtime):
        """Hidden fbc traps are unknown to hostile observers, not immune."""
        from wakfu_server.combat_effect_area import native_effect_areas
        from wakfu_server.combat_trap_area import verified_trap_characteristics

        observer = runtime.fight.current
        if observer is None:
            return frozenset()
        result = set()
        definitions = None
        for row in getattr(runtime.fight, "native_effect_areas", {}).values():
            if row.get("native_area_contract") != "fbc":
                continue
            if definitions is None:
                definitions = native_effect_areas()
            definition = definitions.get(str(row["reference"]))
            if definition is None:
                raise ValueError("Missing native observer trap prototype")
            verified_trap_characteristics(row, definition)
            if trap_hidden_from(runtime.fight, observer, row):
                result.add(row["uid"])
        return frozenset(result)

    def observation_properties(self, runtime):
        """Read current PB through the same profile/live authority as casting.

        Fresh ordinary fighters legitimately have no live override: their
        complete baseline is owned by OrdinaryActorAuthority's catalog.
        """
        _, adapter = self.factory(
            runtime.fight, runtime.action_id + 1, random.Random(0)
        )
        return {
            actor.id: adapter.actor_authority.properties(runtime.fight, actor)
            for actor in runtime.fight.actors.values()
            if actor.hp > 0
        }

    def factory(self, fight, action_id, rng, *, critical=False, compiled=None):
        from wakfu_server.spells import validate_deck
        from wakfu_server.combat_ordinary_authority import (
            OrdinaryActorAuthority,
            ordinary_cast_authority,
        )
        from wakfu_server.combat_summon import RegisteredSummonAuthority
        from wakfu_server.combat_npc_spellbook import ordinary_npc_spellbook
        from wakfu_server.combat_native_timing_context import NativeEffectTimingProvider
        from wakfu_server.spell_audit import states_catalog
        from wakfu_server.combat_runtime_adapter import NativeServerRuntimeAdapter
        from wakfu_server.combat_effect_runtime import NativeEffectRuntimeFactory
        from wakfu_server.combat_npc_attack import npc_runtime_catalog
        from wakfu_server.combat_static_catalogs import characteristic_registry
        from wakfu_server.combat_relative_probability import RelativeGroupAuthority
        from wakfu_server.combat_random_group import RandomGroupAuthority

        registrations = getattr(fight, "native_summon_registrations", {})
        ordinary_ids = set(fight.actors) - set(registrations)
        chars = {i: c for i, c in self.characters.items() if i in ordinary_ids}
        from wakfu_server.combat_ordinary_reinforcement_sources import (
            current_monster_sources,
        )

        sources = current_monster_sources(
            fight, self.monsters, map_id=self.characters[self.viewer_id].get("map_id")
        )
        monsters = {i: c for i, c in sources.items() if i in ordinary_ids}
        selected = {
            i: validate_deck(self.decks[i], c["breed"], c["level"])
            for i, c in chars.items()
        }
        actors = RegisteredSummonAuthority(
            OrdinaryActorAuthority(
                characters=chars,
                monsters=monsters,
                decks={
                    i: frozenset(d["active"] + d["passive"])
                    for i, d in selected.items()
                },
                excluded_decks={i: frozenset(self.excluded_decks[i]) for i in chars},
                deck_blobs={i: self.decks[i] for i in chars},
                deck_caps={
                    i: d["level_cap"] if d["level_cap"] >= 0 else None
                    for i, d in selected.items()
                },
                # Live turn boundaries retain this factory after AI publication.
                # NPC listeners need the same owned book as ordinary player casts.
                npc_spellbook=ordinary_npc_spellbook,
            )
        )
        states = states_catalog()
        cast = ordinary_cast_authority(
            actors=actors,
            timing=NativeEffectTimingProvider(states),
            rng=rng,
            critical=critical,
        )
        adapter = NativeServerRuntimeAdapter(
            actor_authority=actors, cast=cast, viewer_id=self.viewer_id
        )
        contexts = adapter.contexts()
        from .native_damage_observer import current, observe

        damage_observations = current()
        if damage_observations is not None:
            from dataclasses import replace

            contexts = replace(
                contexts, damage=observe(contexts.damage, damage_observations)
            )
        if compiled is None:
            # Shared turn/player boundaries can react through any owned NPC's
            # initial states, including imported internal helper definitions.
            # Explicit NPC casts still pass their per-ability qualified catalog.
            compiled = npc_runtime_catalog(imported=bool(monsters))
        factory = NativeEffectRuntimeFactory(
            effects=compiled.source_effects,
            state_catalog=states,
            characteristic_registry=characteristic_registry(),
            compiled_effects=compiled,
            action_id=action_id,
            contexts=contexts,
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
        from wakfu_server.combat_owned_equipment_factory import (
            OwnedEquipmentRuntimeFactory,
        )

        return OwnedEquipmentRuntimeFactory(factory, compiled), adapter

    def fork(self, fight=None, *, runtime=None):
        source = runtime or self.runtime
        if fight is None:
            try:
                from wakfu_server.combat_preview_copy import scalar_actor_memo
            except ModuleNotFoundError as error:
                if error.name != "wakfu_server.combat_preview_copy":
                    raise
                private = deepcopy(source)
            else:
                private = deepcopy(source, scalar_actor_memo(source.fight))
        else:
            private = deepcopy(source)
            private.fight = deepcopy(fight)
        # Rebind pure callbacks to the complete encounter authority, rather
        # than calling closures belonging to the live socket's single viewer.
        private.turn_start_provider = (
            self.start_boundary if private.turn_start_provider is not None else None
        )
        private.turn_end_provider = (
            self.end_boundary if private.turn_end_provider is not None else None
        )
        private.stats_serializer = None
        private.runtime_stats_serializer = None
        return private

    def _rng(self, fight, action):
        actor = fight.current
        if (
            action.get("type") == "cast"
            and actor is not None
            and actor.id not in self.characters
        ):
            # Compare NPC alternatives with common forecast randomness. Costs,
            # facing and native buffs still affect execution, never the sample.
            # Native usage counters are optional (only tracked for enabled
            # limits); successful NPC cast events provide the universal ordinal.
            target = action.get("targetId")
            ordinal = sum(
                event.get("kind") == "npc_cast"
                and event.get("turn_id") == fight.turn_id
                and event.get("actor_id") == actor.id
                and event.get("spell_id") == action.get("spellId")
                and event.get("target_id") == target
                for event in fight.events
            )
            seed = dict(
                schema="npc-cast-common-randomness-v1",
                fight=fight.id,
                turn=fight.turn_id,
                caster=actor.id,
                caster_turn=actor.turn_count,
                spell=action.get("spellId"),
                level=action.get("level"),
                target=target,
                ordinal=ordinal,
            )
            if target is None:
                seed["cell"] = action.get("target")
        else:
            from wakfu_server.combat_tactical_ai import state_key

            seed = dict(state=state_key(fight), action=action)
        encoded = json.dumps(
            seed,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
        return random.Random(int(hashlib.sha256(encoded).hexdigest(), 16))

    def start_boundary(self, fight, *, actor_id, action_id, forecast=True):
        from wakfu_server.combat_turn_start_boundary import deliver_start_boundary

        from wakfu_server.combat_preview_copy import scalar_actor_memo

        private = _owned_live_boundary_fight(self, fight, "start", forecast)
        if private is None:
            private = deepcopy(fight, scalar_actor_memo(fight))
        rng = (
            self._rng(private, dict(boundary="start", actorId=actor_id))
            if forecast
            else observe_rng(
                "native_oracle.start_boundary", random.Random(), external=False
            )
        )
        factory, _ = self.factory(private, action_id, rng)
        dispatcher, packets = factory(
            private, {"native_retained_container": {"present": False}}
        )
        with private.effect_resolution():
            deliver_start_boundary(
                dispatcher,
                actor_id=actor_id,
                native_events=self.flags.get("native_start_events", True),
                area_callbacks=self.flags.get("native_area_callbacks", False),
            )
        return private, tuple(packets)

    def end_boundary(self, fight, *, actor_id, action_id, forecast=True):
        from wakfu_server.combat_turn_end_boundary import deliver_end_boundary

        from wakfu_server.combat_preview_copy import scalar_actor_memo

        private = _owned_live_boundary_fight(self, fight, "end", forecast)
        if private is None:
            private = deepcopy(fight, scalar_actor_memo(fight))
        rng = (
            self._rng(private, dict(boundary="end", actorId=actor_id))
            if forecast
            else observe_rng(
                "native_oracle.end_boundary", random.Random(), external=False
            )
        )
        factory, _ = self.factory(private, action_id, rng)
        dispatcher, packets = factory(
            private, {"native_retained_container": {"present": False}}
        )
        with private.effect_resolution():
            deliver_end_boundary(dispatcher, actor_id=actor_id)
        return private, tuple(packets)

    def live_start_boundary(self, fight, **boundary):
        return self.start_boundary(fight, forecast=False, **boundary)

    def live_end_boundary(self, fight, **boundary):
        return self.end_boundary(fight, forecast=False, **boundary)

    def owned_spells(self, fight, actor_id=None):
        from wakfu_server.spells import validate_deck
        from wakfu_server.combat_spell_grant import granted_spells
        from wakfu_server.monsters import native_abilities

        actor = fight.current if actor_id is None else fight.actors.get(actor_id)
        if actor is None or actor.hp <= 0:
            raise ValueError("Missing active native caster")
        if actor.id in self.characters:
            from wakfu_server.combat_class_ai_spell import canonical_class_actions

            actions = canonical_class_actions(
                fight, actor, self.characters[actor.id], self.decks[actor.id]
            )
            return {spell: entry["level"] for spell, entry in actions.items()}
        elif actor.id in getattr(fight, "native_summon_registrations", {}):
            from wakfu_server.combat_summon_spellbook import actor_action_book

            self.descriptor(fight, actor)
            result = {
                row["reference"]: row["level"]
                for row in actor_action_book(actor)["actions"]
            }
        elif actor.id in self.monsters or actor.id in self.companions:
            result = {
                row["spell_id"]: row["spell_level"]
                for row in native_abilities(
                    self.descriptor(fight, actor)["ref"], actor.effective_level
                )
            }
        else:
            raise ValueError("Missing native spell ownership source")
        grants = granted_spells(fight, actor.id)
        if actor.id not in self.characters and any(
            grant["uid"] != spell for spell, grant in grants.items()
        ):
            raise ValueError("Unsupported native NPC temporary spell UID")
        result.update({spell: grant["level"] for spell, grant in grants.items()})
        return result

    def native_target_envelope(self, fight, actor_id, *, action_id=None):
        """Return a current-state, fail-open range envelope for the repertoire."""
        check()
        actor = fight.actors.get(actor_id)
        if (
            actor is None
            or actor.hp <= 0
            or fight.current is None
            or fight.current.id != actor_id
        ):
            return None
        try:
            from wakfu_server.combat_native_spell_casting import (
                catalog as native_casting_catalog,
                definition as native_casting_definition,
            )
            from wakfu_server.combat_casting_context import casting_root_catalog
            from wakfu_server.combat_casting_range import resolve_range
            from .native_target_mask import derive_native_target_envelope

            roots = casting_root_catalog()
            overrides = roots.get("normal_casting_overrides")
            area_types = (
                overrides.get("area_types") if isinstance(overrides, dict) else None
            )
            if (
                not isinstance(overrides, dict)
                or set(overrides) != {"categories", "area_types"}
                or not isinstance(overrides.get("categories"), dict)
                or set(overrides["categories"]) != {"txX", "txZ", "tya", "tyb"}
                or any(
                    type(value) is not int for value in overrides["categories"].values()
                )
                or len(set(overrides["categories"].values())) != 4
                or not isinstance(area_types, dict)
                or set(area_types) != {"rNX", "rNI"}
                or any(type(value) is not int for value in area_types.values())
                or len(set(area_types.values())) != 2
            ):
                return None
            override_categories = {
                overrides["categories"][key] for key in ("txX", "txZ", "tyb")
            }
            owned = self.owned_spells(fight, actor_id)
            # One complete authority/adapter per actor state; only the native
            # condition context and exact table selection vary per ability.
            check()
            factory, adapter = self.factory(
                fight,
                (
                    getattr(self.runtime, "action_id", 0)
                    if action_id is None
                    else action_id
                )
                + 1,
                random.Random(0),
            )
            del factory
            check()

            def select(spell, level):
                request = dict(
                    actor_id=actor_id,
                    spell_uid=spell,
                    target=tuple(actor.position),
                )
                context = adapter.cast_condition(fight, request)
                selected = native_casting_definition(
                    spell,
                    level,
                    context,
                    actor.spell_ap_cost_modifiers,
                    calculate_costs=False,
                )
                return selected, context

            def range_for(spell, level, rule, context):
                # `resolve_range` reads the actual caster RANGE, carried state,
                # fight property 2 and category modifiers from this live state.
                return resolve_range(rule, actor, context)

            position = tuple(actor.position)
            return derive_native_target_envelope(
                actor_id=actor_id,
                origin=position,
                owned_spells=owned,
                casting_catalog=native_casting_catalog(),
                override_categories=override_categories,
                resolve_current=select,
                resolve_range=range_for,
            )
        except TimeoutError:
            raise
        except Exception:
            # The repertoire itself remains available. Any missing or newer
            # native authority simply disables this optional advisory mask.
            return None

    def native_casting_root_prerequisites(
        self, fight, actor_id, source_state, *, owned_spells=None
    ):
        """Certify NPC spells blocked by absent authoritative casting roots.

        The NPC cast path selects roots from the positive-level baseline row,
        independent of target cell and conditional range selection. A missing
        root record therefore rejects every target for that spell. Unknown
        schemas and level-zero records are omitted so the planner fails open.
        """
        check()
        actor = fight.actors.get(actor_id)
        registrations = getattr(fight, "native_summon_registrations", {})
        if (
            actor is None
            or actor.hp <= 0
            or actor_id in self.characters
            or (actor_id not in self.monsters and actor_id not in registrations)
            or type(source_state) is not str
            or type(fight.sequence) is not int
        ):
            return None
        try:
            from wakfu_server.combat_native_spell_casting import catalog
            from wakfu_server.combat_casting_context import casting_root_catalog

            owned = (
                self.owned_spells(fight, actor_id)
                if owned_spells is None
                else owned_spells
            )
            if not isinstance(owned, dict):
                return None
            casting = catalog()
            root_catalog = casting_root_catalog()
            root_records = root_catalog.get("roots")
            if not isinstance(casting, dict) or not isinstance(root_records, dict):
                return None
            unavailable = []
            for spell_id, level in sorted(owned.items()):
                check()
                if type(spell_id) is not int or type(level) is not int or level <= 0:
                    continue
                record = casting.get(str(spell_id))
                if record is None:
                    unavailable.append(
                        dict(
                            spellId=spell_id,
                            level=level,
                            reason="missing_casting_table",
                            missingRootIds=[],
                        )
                    )
                    continue
                levels = record.get("levels") if isinstance(record, dict) else None
                index = level - 1
                if not isinstance(levels, list) or index < 0 or index >= len(levels):
                    continue
                baseline = levels[index]
                if (
                    not isinstance(baseline, list)
                    or len(baseline) != 3
                    or not isinstance(baseline[2], list)
                    or any(type(root) is not int for root in baseline[2])
                ):
                    continue
                missing = [
                    root
                    for root in baseline[2]
                    if not isinstance(root_records.get(str(root)), dict)
                    or "native_casting_collision_area" not in root_records[str(root)]
                ]
                if missing:
                    unavailable.append(
                        dict(
                            spellId=spell_id,
                            level=level,
                            reason="missing_root_metadata",
                            missingRootIds=sorted(set(missing)),
                        )
                    )
            check()
            return dict(
                schema="native-casting-root-prerequisites-v1",
                sourceState=source_state,
                actorId=actor_id,
                stateRevision=fight.sequence,
                complete=True,
                unavailable=unavailable,
            )
        except TimeoutError:
            raise
        except Exception:
            # A newer/unknown catalog shape is not evidence of unavailability.
            return None

    def descriptor(self, fight, actor):
        registrations = getattr(fight, "native_summon_registrations", {})
        if actor.id in registrations:
            return registered_source(actor, registrations[actor.id])
        source = (
            self.characters.get(actor.id)
            if actor.id in self.characters
            else (
                self.companions.get(actor.id)
                if actor.id in self.companions
                else self.monsters.get(actor.id)
            )
        )
        if actor.id in self.companions:
            from wakfu_server.combat_companions import (
                registered_source as registered_companion_source,
            )

            if registered_companion_source(fight, actor, source) is None:
                raise ValueError("Companion differs from its captured native authority")
        if source is None or source.get("id") != actor.id:
            raise ValueError("Missing native actor source")
        return source

    def visible(self, fight, source, target):
        from wakfu_server.combat_los import authoritative_visible
        from wakfu_server.combat_obstacle_condition import footprint

        actor = fight.current
        descriptor = self.descriptor(fight, actor)
        map_id = descriptor.get("map_id")
        if map_id is None:
            raise ValueError("Missing native encounter map authority")
        return authoritative_visible(
            map_id,
            source,
            target,
            fight,
            blocking_footprints={
                a.id: footprint(a.position, a.physical_radius)
                for a in fight.actors.values()
                if a.hp > 0
            },
        )

    def coordination_for_action(self, action):
        """Draft only; the publication owner confirms it after native delivery."""
        if action.get("type") != "cast":
            return None
        from wakfu_server.combat_native_spell_casting import definition

        from ..planning.corridor_reservations import draft

        fight, actor = self.runtime.fight, self.runtime.fight.current
        # The turn driver owns NPC casts. Their conditional casting authority
        # is exactly the one used by cast(), including current modifiers.
        if actor.id in self.characters:
            return None
        _, adapter = self.factory(
            fight, self.runtime.action_id + 1, self._rng(fight, action)
        )
        context = adapter.cast_condition(
            fight,
            dict(
                actor_id=actor.id,
                spell_uid=action["spellId"],
                target=tuple(action["target"]),
            ),
        )
        rule = definition(
            action["spellId"], action["level"], context, actor.spell_ap_cost_modifiers
        )
        if not rule["line_of_sight"]:
            return None
        record = draft(fight, actor, action, self.descriptor(fight, actor)["map_id"])
        if record is not None:
            record.update(
                instanceId=self.runtime.tactical_encounter_id,
                sourceRevision=fight.sequence,
            )
        return record

    def cast(self, runtime, action, *, forecast=True):
        from wakfu_server.combat_spell_transaction import prepare_spell_transaction
        from wakfu_server.combat_cast import _validate_target
        from wakfu_server.combat_native_spell_casting import definition
        from wakfu_server.combat_spell_grant import granted_spells
        from wakfu_server.combat_npc_spell import prepare_validated_npc_spell
        from wakfu_server.combat_npc_attack import (
            npc_runtime_catalog,
            npc_spell_catalog,
        )
        from wakfu_server.combat_npc_activation import imports_enabled

        fight, actor = runtime.fight, runtime.fight.current
        if fight.phase != "active" or actor is None or actor.hp <= 0:
            raise ValueError("Missing active native caster")
        if (
            not isinstance(action, dict)
            or action.get("type") != "cast"
            or set(action) - {"type", "spellId", "level", "targetId", "target"}
        ):
            raise ValueError("Invalid native oracle cast")
        spells = self.owned_spells(fight)
        spell, level, target = (
            action.get("spellId"),
            action.get("level"),
            action.get("target"),
        )
        if (
            type(spell) is not int
            or spell not in spells
            or type(level) is not int
            or level != spells[spell]
            or not isinstance(target, list)
            or len(target) != 3
            or any(type(c) is not int for c in target)
        ):
            raise ValueError("Native caster does not own requested spell/level/target")
        if actor.id not in self.characters:
            from wakfu_server.combat_ai_callback_spells import check_deliberate_cast

            check_deliberate_cast(fight, self.monsters, spell)
        rng = (
            self._rng(fight, action)
            if forecast
            else observe_rng("native_oracle.cast", random.Random(), external=False)
        )
        compiled = None
        if actor.id not in self.characters:
            descriptor = self.descriptor(fight, actor)
            policy = npc_spell_catalog().get("activation_policy")
            imported = imports_enabled(
                policy, descriptor["ref"], actor.effective_level, spell
            )
            if not imported and actor.id in getattr(
                fight, "native_summon_registrations", {}
            ):
                from .native_summon_dependencies import registered_dependency_enabled

                imported = registered_dependency_enabled(
                    fight, actor, self.monsters, policy, spell, level
                )
            compiled = npc_runtime_catalog(imported=imported)
        factory, adapter = self.factory(
            fight, runtime.action_id + 1, rng, compiled=compiled
        )
        if actor.id in self.characters:
            char = self.characters[actor.id]
            from wakfu_server.combat_class_ai_spell import (
                canonical_class_actions,
                prepare_class_ai_plan,
            )
            from wakfu_server.combat_spell_transaction import _prepare_spell_transaction

            entry = canonical_class_actions(fight, actor, char, self.decks[actor.id])[
                spell
            ]
            uid = entry["uid"]
            server_ai = effective_server_controlled(fight, actor)
            prepare = (
                _prepare_spell_transaction if server_ai else prepare_spell_transaction
            )
            tx = prepare(
                struct.pack(">qqiih", actor.id, uid, *target),
                char,
                fight,
                effective_input_owner(fight, actor),
                self.decks[actor.id],
                wp_current=actor.effect_stats[4],
                action_id=runtime.action_id + 1,
                line_of_sight=lambda a, b, state: self.visible(state, a, b),
                runtime_factory=factory,
                conditional_context=lambda request, state: adapter.cast_condition(
                    state, request
                ),
                critical=False,
                **({"plan_builder": prepare_class_ai_plan} if server_ai else {}),
            )
            if action.get("targetId") != tx.plan["target_id"]:
                raise ValueError(
                    "Native cast target identity differs from requested cell"
                )
            return tx
        request = dict(actor_id=actor.id, spell_uid=spell, target=tuple(target))
        from wakfu_server.combat_npc_area_preflight import npc_cast_condition

        context = npc_cast_condition(
            adapter,
            fight,
            request,
            factory=factory,
            enabled=imported,
        )
        rule = definition(spell, level, context, actor.spell_ap_cost_modifiers)
        plan = _validate_target(
            request,
            actor,
            fight,
            actor.effect_stats[4],
            rule["costs"],
            rule,
            rule["roots"],
            level,
            lambda a, b, state: self.visible(state, a, b),
            spell,
            context,
        )
        if action.get("targetId") != plan["target_id"]:
            raise ValueError(
                "Native NPC cast target identity differs from requested cell"
            )
        return prepare_validated_npc_spell(
            fight,
            plan,
            rule,
            descriptor,
            factory=factory,
            action_id=runtime.action_id + 1,
            monsters=self.monsters,
        )

    def preview_with_evidence(self, runtime, action):
        from .native_damage_observer import capture

        with capture() as samples:
            private, packets, transaction = self.preview(runtime, action)
        return private, packets, transaction, samples

    def preview(self, runtime, action, *, forecast=True):
        return self._preview(runtime, action, forecast=forecast, candidate=None)

    def _preview(self, runtime, action, *, forecast, candidate):
        check()
        from wakfu_server.combat_cast_facing import DIRECTIONS
        from wakfu_server.combat_movement import movement

        if runtime.awaiting_ack is not None or runtime.pending:
            raise ValueError("Native preview source has pending presentation")
        private = self.fork(runtime=runtime) if candidate is None else candidate
        if not isinstance(action, dict):
            raise ValueError("Invalid native oracle action")
        kind = action.get("type")
        if kind == "cast":
            tx = self.cast(private, action, forecast=forecast)
            private.fight = tx.fight
            private.action_id = tx.action_id
            return private, tx.packets, tx
        actor = private.fight.current
        if private.fight.phase != "active" or actor is None or actor.hp <= 0:
            raise ValueError("Missing active native actor")
        if kind == "portal_travel":
            from .native_portal_travel import apply_portal_travel

            return apply_portal_travel(self, private, action, forecast=forecast)
        if kind == "move":
            if set(action) != {"type", "path"} or not isinstance(action["path"], list):
                raise ValueError("Invalid native movement action")
            path, origin = action["path"], actor.position
            if (
                not 1 <= len(path) <= actor.mp
                or private.fight.edges is None
                or any(
                    not isinstance(cell, list)
                    or len(cell) != 3
                    or any(type(v) is not int for v in cell)
                    for cell in path
                )
            ):
                raise ValueError(
                    "Native movement requires a complete directed XYZ route"
                )
            # A forecast can start from a reconstructed encounter whose pure
            # runtime providers are intentionally absent from checkpoints.
            # Bind the same complete owned actor authority as native casts.
            movement_rng = random.Random()
            if not forecast:
                movement_rng = observe_rng(
                    "native_oracle.movement", movement_rng, external=False
                )
            movement_factory, _ = self.factory(
                private.fight,
                private.action_id + 2,
                movement_rng,
            )
            private.fight.native_rail_movement_authority = (
                movement_factory.native_rail_movement_authority
            )
            callbacks = []
            step_callback = None
            # Player movement retains its established transaction path. NPC
            # previews and real commits share this stepwise resource delivery.
            # Step effects can return control or replace the actor. Pick the
            # callback path once so the same walk cannot replay as player input.
            server_move = effective_server_controlled(private.fight, actor)
            if server_move and self.flags.get("native_area_callbacks", False):
                if forecast:
                    movement_rng.setstate(self._rng(private.fight, action).getstate())

                from wakfu_server.combat_owned_movement_step import npc_step_preview
                from wakfu_server.performance_profiler import PROFILER

                # A real NPC walk already runs inside an isolated fork. Keep
                # the per-step copy for forecasts and custom providers.
                owned_walk = (
                    forecast is False
                    and type(self) is _GC_ORACLE_TYPE
                    and self.runtime is runtime
                    and type(self).preview is _OWNED_NPC_PREVIEW
                    and type(self).fork is _OWNED_NPC_FORK
                    and type(self).factory is _GC_ORACLE_FACTORY
                    and not any(
                        name in vars(self) for name in ("preview", "fork", "factory")
                    )
                )

                def step_callback(fight, moving_actor, before, cell):
                    moving_actor.direction = DIRECTIONS[
                        (cell[0] - before[0], cell[1] - before[1])
                    ]
                    from wakfu_server.combat_voluntary_movement_events import (
                        deliver_voluntary_movement,
                    )
                    from wakfu_server.combat_movement_payment_events import (
                        consume_step_payment,
                        replay_movement_payment,
                    )
                    from wakfu_server.combat_equipment_tackle_events import (
                        tackle_departure_preview,
                    )
                    from wakfu_server.combat_area_boundary import adopt_fight
                    from wakfu_server.combat_preview_copy import scalar_actor_memo

                    payment = consume_step_payment(
                        fight, actor_id=moving_actor.id, origin=before, path=[cell]
                    )
                    with npc_step_preview(
                        runtime,
                        private,
                        payment,
                        enabled=owned_walk and fight is private.fight,
                    ) as owned, PROFILER.span("combat.ai_turn.step.effects"):
                        preview = (
                            fight
                            if owned
                            else deepcopy(fight, scalar_actor_memo(fight))
                        )
                        factory, _ = self.factory(
                            preview, private.action_id + 2, movement_rng
                        )
                        dispatcher, packets = factory(
                            preview, {"native_retained_container": {"present": False}}
                        )
                        with tackle_departure_preview(
                            fight, preview, payment
                        ), preview.effect_resolution():
                            with PROFILER.span("combat.ai_turn.step.payment"):
                                replay_movement_payment(dispatcher, payment)
                            if (
                                preview.phase == "active"
                                and preview.actors[moving_actor.id].hp > 0
                            ):
                                deliver_voluntary_movement(
                                    dispatcher,
                                    actor_id=moving_actor.id,
                                    from_cell=before,
                                    to_cell=cell,
                                    action_id=private.action_id + 1,
                                )
                                dispatcher.native_area_events.movement(
                                    moving_actor.id, from_cell=before, to_cell=cell
                                )
                        if not owned:
                            adopt_fight(fight, preview)
                    callbacks.extend(packets)

            if not server_move:
                event = private.fight.move(
                    effective_input_owner(private.fight, actor), actor.id, path
                )
            else:
                with private.fight.effect_resolution():
                    event = private.fight.server_move(
                        actor.id, path, step_callback=step_callback
                    )
            if not server_move and self.flags.get("native_area_callbacks", False):
                previous = origin if len(path) == 1 else path[-2]
                actor.direction = DIRECTIONS[
                    (path[-1][0] - previous[0], path[-1][1] - previous[1])
                ]
                # Preserve the established controlled-actor callback path.
                if forecast:
                    movement_rng.setstate(self._rng(private.fight, action).getstate())
                dispatcher, callbacks = movement_factory(
                    private.fight, {"native_retained_container": {"present": False}}
                )
                before = origin
                with private.fight.effect_resolution():
                    for cell in map(tuple, path):
                        from wakfu_server.combat_qi_fight import move_registered_actor

                        move_registered_actor(private.fight, actor, cell)
                        dispatcher.native_area_events.movement(
                            actor.id, from_cell=before, to_cell=cell
                        )
                        before = cell
                        if private.fight.phase != "active" or actor.hp <= 0:
                            break
                if actor.position != tuple(path[-1]):
                    raise ValueError(
                        "Native movement interrupted before requested destination"
                    )
            path = [tuple(cell) for cell in event["path"]]
            if not self.flags.get("native_area_callbacks", False):
                previous = origin if len(path) == 1 else path[-2]
                actor.direction = DIRECTIONS[
                    (path[-1][0] - previous[0], path[-1][1] - previous[1])
                ]
            private.action_id += 1
            packets = [
                movement(
                    private.fight.id,
                    private.action_id,
                    actor.id,
                    [origin, *path],
                    actor.direction,
                    on_rails=event.get("on_rails") is True,
                )
            ]
            if callbacks:
                private.action_id += 1
                packets.extend(callbacks)
            from wakfu_server.combat_tackle_loss_messages import tackle_loss_messages
            from wakfu_server.combat_snapshot_actor_visibility import (
                hidden_snapshot_actor_ids,
            )

            if not forecast and actor.id not in hidden_snapshot_actor_ids(
                private.fight
            ):
                packets.extend(
                    tackle_loss_messages(
                        private.fight.id, private.action_id, actor.id, event
                    )
                )
            return private, tuple(packets), None
        if kind == "end_turn":
            if set(action) != {"type"}:
                raise ValueError("Invalid native end-turn action")
            packets = (
                private.end_turn(
                    effective_input_owner(private.fight, actor),
                    actor.id,
                    actor.turn_count,
                )
                if not effective_server_controlled(private.fight, actor)
                else private.end_server_turn(actor.id, private.fight.turn_id)
            )
            # These acknowledgments are confined to the forecast instance.
            if private.awaiting_ack is not None:
                packets += private.acknowledge_turn(
                    struct.pack(">i", private.awaiting_ack)
                )
            return private, tuple(packets), None
        raise ValueError("Unsupported native oracle action")

    def commit(self, action, *, stats_serializer, defensive_facing=None):
        from wakfu_server.combat_npc_reproduction import npc_commit_scope

        with npc_commit_scope(self, action, stats_serializer) as capture:
            packets = self._commit(
                action,
                stats_serializer=stats_serializer,
                defensive_facing=defensive_facing,
            )
            if capture is not None:
                capture.packets(packets)
            return packets

    def _commit(self, action, *, stats_serializer, defensive_facing=None):
        """Stage all native packets before adopting the selected live action.

        This runs only on the encounter owner thread. End-turn ACKs remain
        real client barriers; private forecast ACKs never enter this path.
        """
        from wakfu_server.performance_profiler import PROFILER
        from wakfu_server.combat_area_boundary import adopt_runtime
        from wakfu_server.combat_spell_commit import commit_spell_transaction
        from wakfu_server.combat_wire import actor_state

        check()
        runtime = self.runtime
        if runtime.awaiting_ack is not None or runtime.pending:
            raise ValueError("Previous native action is not synchronized")
        if not callable(stats_serializer) or not isinstance(action, dict):
            raise ValueError("Missing native commit action or serializer")

        def fingerprint():
            return self._complete_fingerprint(
                dict(
                    runtime=runtime,
                    authorities=self.authorities(runtime),
                    flags=self.flags,
                )
            )

        from .native_callback_authority import capture_native_callbacks

        callback_provenance = capture_native_callbacks(runtime)
        lifecycle = native_boundary_owner(self, runtime)
        from .native_commit_capability import owns_shared_native_action

        from .native_stats import _GC_STATS_METHODS, _GC_STATS_TYPE

        kind = action.get("type")

        stats_methods_owned = (
            type(stats_serializer) is _GC_STATS_TYPE
            and _GC_STATS_TYPE.__getattribute__ is object.__getattribute__
            and all(
                getattr(_GC_STATS_TYPE, name) is method
                for name, method in _GC_STATS_METHODS.items()
            )
            and not any(name in vars(stats_serializer) for name in _GC_STATS_METHODS)
        )
        runtime_methods_owned = (
            _OWNED_RUNTIME_TYPE.__getattribute__ is object.__getattribute__
            and "fight" not in vars(_OWNED_RUNTIME_TYPE)
            and _OWNED_RUNTIME_TYPE.end_turn is _OWNED_END_TURN
            and _OWNED_RUNTIME_TYPE.end_server_turn is _OWNED_END_SERVER_TURN
            and "end_turn" not in vars(runtime)
            and "end_server_turn" not in vars(runtime)
        )
        action_runtime_methods = (
            _RUNTIME_ACTION_METHODS.get(kind, ()) if type(kind) is str else ()
        )
        runtime_action_methods_owned = all(
            getattr(_OWNED_RUNTIME_TYPE, name) is method and name not in vars(runtime)
            for name, method in action_runtime_methods
        )
        action_oracle_methods = (
            _GC_ORACLE_ACTION_METHODS.get(kind, ()) if type(kind) is str else ()
        )
        oracle_action_methods_owned = all(
            getattr(_GC_ORACLE_TYPE, name) is method
            for name, method in action_oracle_methods
        ) and not any(name in vars(self) for name, _ in action_oracle_methods)
        fight_methods_owned = _native_fight_action_methods_owned(runtime.fight, kind)
        action_helper_owned = _native_action_helper_owned(
            kind, commit_spell_transaction
        )

        shared_native_action_owned = (
            type(action) is dict
            and type(kind) is str
            and kind in {"end_turn", "cast", "move"}
            and (
                kind != "move"
                or (
                    self.runtime is runtime
                    and runtime.fight.current is not None
                    and effective_server_controlled(
                        runtime.fight, runtime.fight.current
                    )
                    and type(action.get("path")) is list
                    and all(
                        type(point) is list and all(type(x) is int for x in point)
                        for point in action["path"]
                    )
                )
            )
            and owns_shared_native_action(runtime, kind)
            and type(self) is _GC_ORACLE_TYPE
            and getattr(self.commit, "__func__", None) is _GC_ORACLE_COMMIT
            and type(runtime) is _OWNED_RUNTIME_TYPE
            and runtime_methods_owned
            and runtime_action_methods_owned
            and oracle_action_methods_owned
            and fight_methods_owned
            and action_helper_owned
            and stats_methods_owned
            and callback_provenance is not None
            and type(lifecycle) is _GC_ORACLE_TYPE
            and vars(lifecycle).get("runtime", object()) is None
            and vars(lifecycle).get("_native_boundary_fight_id") == runtime.fight.id
        )
        # run_shared_turn issued this runtime from the private encounter clone
        # made under shared.lock. It serializes one native owner with a claim,
        # then rejects stale work by claim + sequence before publication. For
        # these exact native action paths, providers are certified and the
        # candidate is private, so serializing both complete object graphs is
        # redundant. Direct/custom commits retain the original source guard.
        with PROFILER.span("combat.ai_turn.commit.identity"):
            source = None if shared_native_action_owned else fingerprint()

        from wakfu_server.combat_preview_copy import scalar_actor_memo

        with PROFILER.span("combat.ai_turn.commit.clone"):
            candidate = deepcopy(runtime, scalar_actor_memo(runtime.fight))
        candidate.turn_start_provider = (
            lifecycle.live_start_boundary
            if candidate.turn_start_provider is not None
            else None
        )
        candidate.turn_end_provider = (
            lifecycle.live_end_boundary
            if candidate.turn_end_provider is not None
            else None
        )
        if isinstance(stats_serializer, NativeStats):
            candidate.stats_serializer = stats_serializer.for_fight(candidate.fight)
            candidate.runtime_stats_serializer = candidate.stats_serializer
        if (
            type(self) is _GC_ORACLE_TYPE
            and getattr(self.commit, "__func__", None) is _GC_ORACLE_COMMIT
            and type(stats_serializer) is NativeStats
        ):
            from .native_callback_authority import renew_native_callbacks

            renew_native_callbacks(candidate, callback_provenance)
        if defensive_facing is not None and (
            kind != "end_turn"
            or not isinstance(defensive_facing, dict)
            or runtime.fight.current is None
            or defensive_facing.get("actorId") != runtime.fight.current.id
            or defensive_facing.get("turnId") != runtime.fight.turn_id
            or defensive_facing.get("stateRevision") != runtime.fight.sequence
        ):
            raise ValueError("Stale defensive facing evidence")
        pending_facing = None
        if kind == "end_turn":
            if set(action) != {"type"} or candidate.fight.current is None:
                raise ValueError("Invalid native end-turn commit")
            actor = candidate.fight.current
            from contextlib import nullcontext
            from types import MethodType
            from wakfu_server.combat_native_action_ids import owned_native_delivery

            controlled = not effective_server_controlled(candidate.fight, actor)
            boundary = candidate.end_turn if controlled else candidate.end_server_turn
            original = _OWNED_END_TURN if controlled else _OWNED_END_SERVER_TURN
            owned = (
                type(self) is _GC_ORACLE_TYPE
                and type(candidate) is _OWNED_RUNTIME_TYPE
                and _OWNED_RUNTIME_TYPE.__getattribute__ is object.__getattribute__
                and "fight" not in vars(_OWNED_RUNTIME_TYPE)
                and type(boundary) is MethodType
                and boundary.__self__ is candidate
                and boundary.__func__ is original
                and capture_native_callbacks(candidate) is not None
            )
            if shared_native_action_owned and owned and not controlled:
                from wakfu_server.combat_ai_facing import PendingFacing
                from .native_deadline import expired

                # Admit the mandatory boundary only while the proposal is
                # current. Facing remains optional after native END effects.
                check()
                pending_facing = PendingFacing(defensive_facing, expired)
                defensive_facing = pending_facing
            with (
                PROFILER.span("combat.ai_turn.commit.end"),
                owned_native_delivery(candidate, original) if owned else nullcontext(),
            ):
                packets = (
                    boundary(
                        effective_input_owner(candidate.fight, actor),
                        actor.id,
                        actor.turn_count,
                    )
                    if controlled
                    else boundary(
                        actor.id,
                        candidate.fight.turn_id,
                        defensive_facing=defensive_facing,
                    )
                )
        elif kind == "cast":
            with PROFILER.span("combat.ai_turn.commit.cast"):
                transaction = self.cast(candidate, action, forecast=False)
            from wakfu_server.combat_owned_spell_delivery import owned_spell_delivery

            with PROFILER.span(
                "combat.ai_turn.commit.spell_delivery"
            ), owned_spell_delivery(
                candidate, transaction, enabled=shared_native_action_owned
            ):
                packets = commit_spell_transaction(
                    candidate, transaction, stats_serializer=stats_serializer
                )
        elif kind == "portal_travel":
            from .native_portal_travel import apply_portal_travel

            candidate, packets, _ = apply_portal_travel(
                self,
                candidate,
                action,
                forecast=False,
                stats_serializer=stats_serializer,
            )
            packets = candidate.prepare_delivery(list(packets))
        elif kind == "move":
            from wakfu_server.combat_movement_runtime import movement_stats_snapshots

            with PROFILER.span("combat.ai_turn.commit.move"):
                if shared_native_action_owned:
                    # The commit already cloned the runtime and its fight.
                    # Movement only changes the fork's fight and action ID.
                    # Keep the source for differential stats and rollback.
                    private, effects, _ = self._preview(
                        runtime, action, forecast=False, candidate=candidate
                    )
                else:
                    private, effects, _ = self.preview(runtime, action, forecast=False)
            packets = list(effects) + [candidate._flush()]
            from wakfu_server.combat_snapshot_actor_visibility import (
                hidden_snapshot_actor_ids,
            )

            hidden = hidden_snapshot_actor_ids(private.fight)
            fast_walk = os.environ.get("WAKFU_FAST_NPC_PLAYBACK") == "1"
            compare_bystanders = False
            if fast_walk and shared_native_action_owned:
                from ..bridge.npc_playback import (
                    can_compare_walk_bystanders,
                    unchanged_bystander,
                )

                compare_bystanders = can_compare_walk_bystanders(
                    private, runtime.fight.current.id, packets
                )
            redundant = set()
            for actor in private.fight.actors.values():
                if actor.id in hidden:
                    continue
                stats = stats_serializer(actor, private.fight)
                snapshots = (stats,)
                previous = runtime.fight.actors.get(actor.id)
                if previous is not None and (
                    actor.id == runtime.fight.current.id
                    or actor.position == previous.position
                ):
                    old_stats = stats_serializer(previous, runtime.fight)
                    snapshots = movement_stats_snapshots(
                        stats,
                        old_stats,
                        actor=actor,
                        position_owned=actor.id == runtime.fight.current.id,
                    )
                    if compare_bystanders and actor.id != runtime.fight.current.id:
                        if unchanged_bystander(
                            actor, previous, stats, old_stats, snapshots
                        ):
                            redundant.update((len(packets), len(packets) + 1))
                packets.extend(
                    (
                        12873,
                        actor_state(
                            12873,
                            private.fight.id,
                            actor.id,
                            snapshot,
                        ),
                    )
                    for snapshot in snapshots
                )
            packets.append(candidate._flush())
            candidate.fight, candidate.action_id = private.fight, private.action_id
            if fast_walk:
                from ..bridge.npc_playback import project_walk

                packets = project_walk(
                    candidate, runtime.fight.current.id, packets, redundant=redundant
                )
            packets = candidate.prepare_delivery(packets)
        else:
            raise ValueError("Unsupported native commit action")
        # AI actions use the same death presentation boundary as player casts.
        # Damage/retirement alone releases geometry but leaves the client actor
        # visible. Stage these packets on the private candidate so a failure
        # cannot publish a partial action or mark a live death as delivered.
        from wakfu_server.combat_death import newly_registered_death_messages

        packets = list(packets)
        packets.extend(
            newly_registered_death_messages(
                candidate, after_sequence=runtime.fight.sequence
            )
        )
        if source is not None and fingerprint() != source:
            raise ValueError("Native source changed while staging action delivery")
        # Without advisory input this is already the mandatory fallback.
        # Replaying it would run END effects and draw their RNG twice.
        # Shared publication still checks the claim, actor and sequence.
        if pending_facing is None or not pending_facing.fallback:
            check()
        with PROFILER.span("combat.ai_turn.commit.adopt"):
            adopt_runtime(runtime, candidate)
        return packets

    def _complete_fingerprint(self, value):
        # The Oracle owns one local identity scope for the whole turn. Only
        # opaque lineage tokens are retained; fights/checkpoints are not.
        from ..context.native_fingerprint import NativeLineages, lineage_scope

        scope = self.__dict__.get("_native_fingerprint_lineages")
        if scope is None:
            scope = self.__dict__.setdefault(
                "_native_fingerprint_lineages", NativeLineages()
            )
        with lineage_scope(scope):
            return complete_fingerprint(value)

    def complete_state(self, runtime):
        return encode(
            dict(
                runtime=runtime, authorities=self.authorities(runtime), flags=self.flags
            )
        )

    def state_identity(self, runtime):
        return self._complete_fingerprint(
            dict(
                runtime=runtime, authorities=self.authorities(runtime), flags=self.flags
            )
        )

    def complete_transition_state(self, runtime, transition):
        # Transaction.fight and runtime.fight share one graph node. Preserve
        # every transaction field, packet and future extension without a
        # second terrain copy or a projection of selected effect outcomes.
        return encode(
            dict(
                runtime=runtime,
                authorities=self.authorities(runtime),
                flags=self.flags,
                transition=transition,
            )
        )

    def complete_transition_bytes(self, runtime, transition):
        return encode_bytes(
            dict(
                runtime=runtime,
                authorities=self.authorities(runtime),
                flags=self.flags,
                transition=transition,
            )
        )

    def complete_state_bytes(self, runtime):
        return encode_bytes(
            dict(
                runtime=runtime, authorities=self.authorities(runtime), flags=self.flags
            )
        )

    def complete_state_parts(self, runtime, transition=None):
        from ..context.native_graph_parts import encode_parts

        value = dict(
            runtime=runtime, authorities=self.authorities(runtime), flags=self.flags
        )
        if transition is not None:
            value["transition"] = transition
        return encode_parts(value)


from wakfu_server.combat_runtime_messages import RuntimeMessages as _OWNED_RUNTIME_TYPE

_OWNED_END_TURN = _OWNED_RUNTIME_TYPE.end_turn
_OWNED_END_SERVER_TURN = _OWNED_RUNTIME_TYPE.end_server_turn
_OWNED_PREPARE_DELIVERY = _OWNED_RUNTIME_TYPE.prepare_delivery
_OWNED_PREPARE_FIGHT_DELIVERY = _OWNED_RUNTIME_TYPE.prepare_fight_delivery
_OWNED_FLUSH = _OWNED_RUNTIME_TYPE._flush

from wakfu_server.combat_state import Fight as _OWNED_FIGHT_TYPE

_OWNED_FIGHT_METHODS = {
    name: getattr(_OWNED_FIGHT_TYPE, name)
    for name in (
        "_current_owned",
        "_in_play",
        "server_move",
        "_move_actor",
        "_event",
        "effect_resolution",
        "end_server_turn",
        "end_turn",
    )
}

_GC_ORACLE_TYPE = NativeOracle
_GC_ORACLE_START = NativeOracle.live_start_boundary
_GC_ORACLE_END = NativeOracle.live_end_boundary
_GC_ORACLE_START_IMPL = NativeOracle.start_boundary
_GC_ORACLE_END_IMPL = NativeOracle.end_boundary
_GC_ORACLE_FACTORY = NativeOracle.factory
_OWNED_NPC_FORK = NativeOracle.fork
_OWNED_NPC_PREVIEW = NativeOracle.preview
_OWNED_PRIVATE_PREVIEW = NativeOracle._preview
_GC_ORACLE_COMMIT = NativeOracle.commit
_GC_ORACLE_CAST = NativeOracle.cast
_GC_ORACLE_RNG = NativeOracle._rng
_GC_ORACLE_OWNED_SPELLS = NativeOracle.owned_spells
_GC_ORACLE_VISIBLE = NativeOracle.visible

_GC_ORACLE_ACTION_METHODS = {
    "move": (
        ("preview", _OWNED_NPC_PREVIEW),
        ("_preview", _OWNED_PRIVATE_PREVIEW),
        ("fork", _OWNED_NPC_FORK),
        ("factory", _GC_ORACLE_FACTORY),
        ("_rng", _GC_ORACLE_RNG),
    ),
    "end_turn": (),
    "cast": (
        ("cast", _GC_ORACLE_CAST),
        ("factory", _GC_ORACLE_FACTORY),
        ("_rng", _GC_ORACLE_RNG),
        ("owned_spells", _GC_ORACLE_OWNED_SPELLS),
        ("visible", _GC_ORACLE_VISIBLE),
    ),
}

_RUNTIME_ACTION_METHODS = {
    "move": (
        ("prepare_delivery", _OWNED_PREPARE_DELIVERY),
        ("_flush", _OWNED_FLUSH),
    ),
    "end_turn": (),
    "cast": (
        ("prepare_fight_delivery", _OWNED_PREPARE_FIGHT_DELIVERY),
        ("prepare_delivery", _OWNED_PREPARE_DELIVERY),
        ("_flush", _OWNED_FLUSH),
    ),
}

_FIGHT_ACTION_METHODS = {
    "move": ("_event", "effect_resolution", "server_move", "_move_actor", "_in_play"),
    "end_turn": ("_current_owned", "end_server_turn", "end_turn"),
    "cast": ("_event", "effect_resolution"),
}


def _native_fight_action_methods_owned(fight, kind):
    names = _FIGHT_ACTION_METHODS.get(kind) if type(kind) is str else None
    if (
        names is None
        or type(fight) is not _OWNED_FIGHT_TYPE
        or _OWNED_FIGHT_TYPE.__getattribute__ is not object.__getattribute__
    ):
        return False
    fields = vars(fight)
    return all(
        getattr(_OWNED_FIGHT_TYPE, name) is _OWNED_FIGHT_METHODS[name]
        and name not in fields
        for name in names
    )


from wakfu_server.combat_movement import movement as _OWNED_MOVEMENT
from wakfu_server.combat_movement_runtime import (
    movement_stats_snapshots as _OWNED_MOVEMENT_STATS,
)


def _native_action_helper_owned(kind, commit_spell_transaction):
    if kind == "move":
        from wakfu_server import combat_movement, combat_movement_runtime

        return (
            combat_movement.movement is _OWNED_MOVEMENT
            and combat_movement_runtime.movement_stats_snapshots
            is _OWNED_MOVEMENT_STATS
        )
    if kind == "cast":
        from wakfu_server import combat_spell_commit

        return (
            commit_spell_transaction is combat_spell_commit.commit_spell_transaction
            and commit_spell_transaction is _GC_COMMIT_SPELL_TRANSACTION
        )
    return kind == "end_turn"


from wakfu_server.combat_spell_commit import (
    commit_spell_transaction as _GC_COMMIT_SPELL_TRANSACTION,
)

_BOUNDARY_FIELDS = frozenset(
    (
        "runtime",
        "characters",
        "monsters",
        "companions",
        "decks",
        "excluded_decks",
        "viewer_id",
        "flags",
        "outcome_features_provider",
    )
)


def native_boundary_owner(oracle, runtime):
    """Give installed lifecycle callbacks source authority without a runtime cycle.

    A planning oracle keeps its strong runtime unchanged. Only exact native,
    runtime-independent lifecycle implementations get a separate callback owner.
    Custom providers and oracle extensions preserve their previous ownership.
    """
    from ..context.native_fingerprint import NativeLineages

    if type(oracle) is not _GC_ORACLE_TYPE or NativeOracle is not _GC_ORACLE_TYPE:
        return oracle
    fields = vars(oracle)
    expected = _BOUNDARY_FIELDS
    if type(fields.get("_native_fingerprint_lineages")) is NativeLineages:
        expected = expected | {"_native_fingerprint_lineages"}
    if (
        fields.keys() != expected
        or oracle.runtime is not runtime
        or oracle.outcome_features_provider is not None
    ):
        return oracle
    for name, original in (
        ("live_start_boundary", _GC_ORACLE_START),
        ("live_end_boundary", _GC_ORACLE_END),
        ("start_boundary", _GC_ORACLE_START_IMPL),
        ("end_boundary", _GC_ORACLE_END_IMPL),
        ("factory", _GC_ORACLE_FACTORY),
    ):
        if getattr(type(oracle), name) is not original:
            return oracle
    owner = object.__new__(_GC_ORACLE_TYPE)
    # Fingerprint lineages belong to the planning turn, never to callbacks.
    owner.__dict__.update((name, fields[name]) for name in _BOUNDARY_FIELDS)
    owner.runtime = None
    owner._native_boundary_fight_id = runtime.fight.id
    return owner


def native_boundary_fight_id(oracle):
    """Identity for actual native callback owners, including runtime-free ones."""
    if type(oracle) is not _GC_ORACLE_TYPE:
        return None
    fields = vars(oracle)
    if fields.get("runtime") is None:
        identity = fields.get("_native_boundary_fight_id")
        return identity if type(identity) is int else None
    fight = getattr(fields["runtime"], "fight", None)
    return getattr(fight, "id", None)


def _owned_live_boundary_fight(oracle, fight, boundary, forecast):
    """Reuse only the exact private fight in its certified live end-turn scope."""
    if (
        forecast
        or type(oracle) is not _GC_ORACLE_TYPE
        or NativeOracle is not _GC_ORACLE_TYPE
    ):
        return None
    from wakfu_server.combat_state import Fight

    if (
        type(fight) is not Fight
        or type(boundary) is not str
        or boundary not in ("start", "end")
    ):
        return None
    fields = vars(oracle)
    if (
        set(fields) != _BOUNDARY_FIELDS | {"_native_boundary_fight_id"}
        or fields.get("runtime") is not None
        or fields.get("_native_boundary_fight_id")
        != object.__getattribute__(fight, "id")
        or fields.get("outcome_features_provider") is not None
    ):
        return None
    expected_live, provider_name = (
        (_GC_ORACLE_START, "turn_start_provider")
        if boundary == "start"
        else (_GC_ORACLE_END, "turn_end_provider")
    )
    if (
        getattr(type(oracle), "live_start_boundary") is not _GC_ORACLE_START
        or getattr(type(oracle), "live_end_boundary") is not _GC_ORACLE_END
        or getattr(type(oracle), "start_boundary") is not _GC_ORACLE_START_IMPL
        or getattr(type(oracle), "end_boundary") is not _GC_ORACLE_END_IMPL
        or getattr(type(oracle), "factory") is not _GC_ORACLE_FACTORY
    ):
        return None
    from wakfu_server.combat_native_action_ids import (
        owned_native_delivery_runtime,
    )

    runtime = owned_native_delivery_runtime(fight)
    if runtime is None:
        return None
    from types import MethodType

    callback = getattr(runtime, provider_name)
    if (
        type(callback) is not MethodType
        or callback.__self__ is not oracle
        or callback.__func__ is not expected_live
    ):
        return None
    return fight
