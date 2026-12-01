"""Focused D135 (native 1349) Sun END1002 recipient regression."""
from dataclasses import replace
import unittest
from types import SimpleNamespace

from wakfu_server import native_catalog
from wakfu_server.combat_effect_dispatch import EffectInvocation
from wakfu_server.combat_effect_resolver import (
    EffectResolutionContext,
    NativeEffectResolver,
)
from wakfu_server.combat_event_replay import NativeCloneAuthority, NativeExternalEvent
from wakfu_server.combat_ombrage_sun import permits_sun_end_population
from wakfu_server.combat_native_events import subscription_selection
from wakfu_server.paths import DATA_ROOT


class D135ShadofangSunRecipientTests(unittest.TestCase):
    def test_original_sun_round_listener_replays_and_wraps_past_grade_eight(self):
        from tests.test_combat_effect_runtime import NativeRuntimeFactoryTests
        from wakfu_server.combat_native_timing_context import (
            NativeEffectTimingProvider,
        )

        fixture = NativeRuntimeFactoryTests()
        document = DATA_ROOT / "combat-state-definitions.json"
        carrier = native_catalog.record(document, "states", 5663)
        effects = {
            str(reference): native_catalog.record(document, "effects", reference)
            for reference in (*carrier["effect_ids"], 266791, 266792)
        }
        fixture.states = {"states": {"5663": carrier}, "effects": effects}
        fixture.registry = native_catalog.load(
            DATA_ROOT / "effect-characteristic-registry.json"
        )
        fixture.setUp(effects={})
        fight = fixture.fight
        boss = fight.actors[-7]
        container = {"present": False}
        dispatcher, _ = fixture.factory()(
            fight, {"native_retained_container": container}
        )
        source = EffectInvocation(
            -1, 1, boss.id, boss.id, boss.position, native_retained_container=container
        )
        timing = NativeEffectTimingProvider(fixture.states)
        self.assertTrue(
            dispatcher.native_retention.apply_state_reference(
                dispatcher.native_state_handler,
                source,
                5663,
                7,
                carrier_context=timing.direct_state_reference(
                    fight, source, 5663, 7, critical=False
                ),
            )
        )

        event = NativeExternalEvent(boss.id, (1003,), 61)
        authority = NativeCloneAuthority(
            lambda effect, invocation, _source: fight.actors[invocation.target_id].hp
            > 0,
            lambda effect, invocation, _source: fixture.condition(
                fight, {}, effect, invocation
            ),
        )
        for expected_grade in (8, 1):
            with self.subTest(grade=expected_grade):
                (listener,) = (
                    entry
                    for entry in dispatcher.native_retention.view().entries
                    if entry.generic_effect == 266790 and entry.manager_id == boss.id
                )
                dispatcher.replay_event(
                    event,
                    authority=authority,
                    eligible_uids=frozenset((listener.uid,)),
                )
                grades = [
                    state.level
                    for state in boss.state_ledger.entries
                    if state.reference == 5663
                ]
                self.assertEqual(grades, [expected_grade])

    def _dispatcher(self, player_count):
        boss = SimpleNamespace(
            id=-2036, team=0, controlled=False, hp=100, position=(5, 5, 0)
        )
        players = [
            SimpleNamespace(id=i, team=1, controlled=True, hp=100, position=(i, 0, 0))
            for i in range(1, player_count + 1)
        ]
        context = {
            "policy": "wakemu.owned-turn-boundary-facts-v1",
            "phase": "end",
            "actor_id": boss.id,
            "turn_id": 7,
            "event_id": 1002,
        }
        parent = EffectInvocation(
            266882, 1, boss.id, boss.id, boss.position, base_uid=44, state_uid=266882
        )
        source = NativeExternalEvent(boss.id, (1002,), 6, turn_boundary_context=context)
        boss.state_ledger = SimpleNamespace(
            entries=(
                SimpleNamespace(
                    uid=266882,
                    reference=5663,
                    caster_id=boss.id,
                    target_id=boss.id,
                    effect_ids=(266882,),
                ),
            )
        )
        fight = SimpleNamespace(
            phase="active",
            current=boss,
            turn_id=7,
            _wakemu_owned_turn_recipient_scope=context,
            actors={a.id: a for a in (*players, boss)},
            native_encounter_roles={
                "map_id": 1229,
                "monster_references": (4770,),
                "player_team": 1,
                "npc_team": 0,
            },
            native_npc_initialization_receipts={
                boss.id: {"ref": 4770, "initialized": True}
            },
            native_owned_group_effects={
                44: {
                    "invocation": {
                        "reference": 266882,
                        "caster_id": boss.id,
                        "target_id": boss.id,
                        "state_uid": 266882,
                    }
                }
            },
        )
        return (
            SimpleNamespace(
                _active_ancestors=(266882, 266883),
                _active_activation=(parent, source, None, None),
                native_retention=SimpleNamespace(fight=fight),
            ),
            boss,
            context,
        )

    def test_matches_all_exact_sun_leaves_independently_of_roster_size(self):
        for count in (3, 2):
            dispatcher, boss, context = self._dispatcher(count)
            for reference in (266883, 266885, 266886):
                dispatcher._active_ancestors = {
                    266883: (266882, 266883),
                    266885: (266882, 266884, 266885),
                    266886: (266882, 266886),
                }[reference]
                invocation = EffectInvocation(
                    reference,
                    1,
                    boss.id,
                    boss.id,
                    boss.position,
                    state_uid=266882,
                    native_explicit_target=True,
                    wakemu_fresh_child_selection=True,
                    native_turn_boundary_context=context,
                )
                if reference == 266883:
                    parameters, criterion, mask, family = (
                        (5672.0, 0.0, 1.0, 0.0, -1.0, 0.0),
                        'IsOnSpecificEffectArea("target", 1349) && IsPlayer() && IsInPlay("target")',
                        1 << 44,
                        304,
                    )
                elif reference == 266885:
                    parameters, criterion, mask, family = (
                        (5673.0, 0.0, 1.0, 0.0, -1.0, 0.0),
                        'IsPlayer("target") && IsInPlay("target") && !HasState(5713, "target")',
                        0,
                        304,
                    )
                else:
                    parameters, criterion, mask, family = (5672.0, 0.0), "", 0, 321
                effect = {
                    "effect_class": family,
                    "parameter_count": len(parameters) // 2,
                    "parameters": parameters,
                    "criteria": criterion,
                    "area_class": "anA",
                    "area_native": "empty",
                    "native_target_selector": {"class": "fcE", "mask": mask},
                }
                self.assertTrue(
                    permits_sun_end_population(dispatcher, effect, invocation)
                )

    def test_unrelated_child_is_not_authorized(self):
        dispatcher, boss, context = self._dispatcher(3)
        dispatcher._active_ancestors = (266882, 999999)
        invocation = EffectInvocation(
            266883,
            1,
            boss.id,
            boss.id,
            boss.position,
            state_uid=266882,
            native_explicit_target=True,
            wakemu_fresh_child_selection=True,
            native_turn_boundary_context=context,
        )
        effect = {
            "effect_class": 304,
            "parameter_count": 3,
            "parameters": (5672.0, 0.0, 1.0, 0.0, -1.0, 0.0),
            "criteria": 'IsOnSpecificEffectArea("target", 1349) && IsPlayer() && IsInPlay("target")',
            "area_class": "anA",
            "area_native": "empty",
            "native_target_selector": {"class": "fcE", "mask": 1 << 44},
        }
        self.assertFalse(permits_sun_end_population(dispatcher, effect, invocation))

    def test_illumination_resolves_population_only_under_the_exact_end_listener(self):
        self.assertEqual(
            subscription_selection(
                masks=[None, None, None, None, None, [1002], None],
                event_ids=(1002,),
                channel=6,
                global_subscription=False,
                reversed_subscription=False,
                flags=[],
                source_present=True,
            ),
            "activate",
        )
        for channel in (60, 61):
            self.assertNotEqual(
                subscription_selection(
                    masks=[None, None, None, None, None, [1002], None],
                    event_ids=(1002,),
                    channel=channel,
                    global_subscription=False,
                    reversed_subscription=False,
                    flags=[],
                    source_present=True,
                ),
                "activate",
            )
        dispatcher, boss, context = self._dispatcher(4)
        dispatcher._active_ancestors = (266882, 266884, 266885)
        actors = dispatcher.native_retention.fight.actors
        invocation = EffectInvocation(
            266885,
            1,
            boss.id,
            boss.id,
            boss.position,
            state_uid=266882,
            native_explicit_target=True,
            wakemu_fresh_child_selection=True,
            native_turn_boundary_context=context,
        )
        effect = {
            "effect_class": 304,
            "parameter_count": 3,
            "parameters": (5673.0, 0.0, 1.0, 0.0, -1.0, 0.0),
            "criteria": 'IsPlayer("target") && IsInPlay("target") && !HasState(5713, "target")',
            "area_class": "anA",
            "area_native": "empty",
            "native_target_selector": {"class": "fcE", "mask": 0},
        }
        resolver = NativeEffectResolver(
            actors=lambda *_: actors.values(),
            native_context=lambda *_: {
                identity: {
                    "bEe": True,
                    "is_eGj": True,
                    "is_eHH": True,
                    "is_Qq": False,
                    "buX": False,
                    "bcR": True,
                    "UNTARGETTABLE_BY_OTHER": False,
                }
                for identity in actors
            },
            context=lambda *_: EffectResolutionContext(
                "EFFECTS_ONLY", "immediate", "actors", True
            ),
            direct_target_policies={"266885": (304, False, False)},
            fresh_group_population=lambda leaf, candidate: permits_sun_end_population(
                dispatcher, leaf, candidate
            ),
        )

        def targets():
            return {
                candidate.target_id
                for candidate in resolver.candidate_invocations(
                    effect, invocation, direct=True
                )
            }

        self.assertEqual(targets(), set(actors))
        dispatcher._active_ancestors = (266882, 266885)
        self.assertEqual(targets(), {boss.id})

    def test_supreme_sun_reselects_only_during_original_carrier_application(self):
        leaves = {
            268092: (268091, 268092),
            268094: (268091, 268093, 268094),
            268095: (268091, 268095),
        }
        policies = {
            str(reference): native_catalog.record(
                DATA_ROOT / "native-direct-target-policies.json", "effects", reference
            )
            for reference in leaves
        }
        for phase, event, channel, prefix in (
            ("start", 1001, 60, (266683, 268740, 266977, 266905)),
            ("end", 1002, 61, (266902, 266904, 266905)),
        ):
            dispatcher, boss, context = self._dispatcher(4)
            fight = dispatcher.native_retention.fight
            fight.current = boss if phase == "start" else fight.actors[1]
            context.update(phase=phase, event_id=event, actor_id=fight.current.id)
            parent = EffectInvocation(
                prefix[0], 1, boss.id, boss.id, boss.position, state_uid=52, base_uid=53
            )
            source = NativeExternalEvent(
                boss.id, (event,), channel, turn_boundary_context=context
            )
            dispatcher._active_activation = (parent, source, None, None)
            boss.state_ledger.entries = (
                SimpleNamespace(
                    uid=55,
                    reference=5674,
                    caster_id=boss.id,
                    target_id=boss.id,
                    effect_ids=(266905,),
                ),
            )
            resolver = NativeEffectResolver(
                actors=lambda *_: fight.actors.values(),
                native_context=lambda *_: {
                    identity: {
                        "bEe": True,
                        "is_eGj": True,
                        "dTE": False,
                        "is_Qq": False,
                        "is_eHH": False,
                    }
                    for identity in fight.actors
                },
                context=lambda *_: EffectResolutionContext(
                    "EFFECTS_ONLY", "immediate", "actors", True
                ),
                direct_target_policies=policies,
                fresh_group_population=lambda effect, invocation: permits_sun_end_population(
                    dispatcher, effect, invocation
                ),
            )
            for reference, suffix in leaves.items():
                with self.subTest(phase=phase, effect=reference):
                    dispatcher._active_ancestors = (*prefix, *suffix)
                    invocation = replace(
                        parent,
                        reference=reference,
                        state_uid=55,
                        base_uid=None,
                        native_explicit_target=True,
                        wakemu_fresh_child_selection=True,
                        native_turn_boundary_context=context,
                    )
                    effect = native_catalog.record(
                        DATA_ROOT / "combat-state-definitions.json",
                        "effects",
                        reference,
                    )
                    targets = resolver.candidate_invocations(
                        effect, invocation, direct=True
                    )
                    self.assertEqual(
                        {row.target_id for row in targets}, set(fight.actors)
                    )
                    dispatcher._active_ancestors = suffix
                    targets = resolver.candidate_invocations(
                        effect, invocation, direct=True
                    )
                    self.assertEqual({row.target_id for row in targets}, {boss.id})
