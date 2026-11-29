"""Verify the global boundary, exact carrier identity and native child target."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

import test_combat_damage_handler as damage_fixture

from wakfu_server.combat_conditions import (
    ConditionActor,
    ConditionContext,
    evaluate_condition,
)

from wakfu_server.combat_damage_handler import DamageExecutionContext
from wakfu_server.combat_effect_dispatch import EffectInvocation
from wakfu_server.combat_effect_removal import _identity_fields
from wakfu_server.combat_effect_targets import select_native_effect_targets
from wakfu_server.combat_event_replay import NativeEventSource, NativeExternalEvent
from wakfu_server.combat_external_turn_recipient import owned_turn_recipient_scope
from wakfu_server.combat_final_modifier import final_modifier_source
from wakfu_server.combat_native_events import (
    subscription_actor_ids,
    subscription_selection,
)
from wakfu_server.combat_redirect_runner import NativeRedirectRunnerHandler
from wakfu_server.combat_samarilion_link_start import samarilion_start_caster
from wakfu_server.combat_stat_handler import StatExecutionContext
from wakfu_server.combat_state import Actor
from wakfu_server.combat_state_ledger import RunningState
from wakfu_server.combat_turn_boundary import prepare_turn_delivery
from wakfu_server.combat_turn_events import TURN_BOUNDARY_POLICY
from wakfu_server.combat_value_transfer import transfer_value_context


class SamarilionLinkStartTest(unittest.TestCase):
    def setUp(self):
        self.boss = SimpleNamespace(id=-4231, team=2, hp=10, position=(0, 1, 0))
        carrier = RunningState(
            193,
            4661,
            1,
            self.boss.id,
            185,
            -1,
            "target",
            False,
            (240522,),
            0,
            True,
            None,
        )
        self.summon = SimpleNamespace(
            id=185,
            team=2,
            hp=2,
            position=(0, 0, 0),
            state_ledger=SimpleNamespace(entries=(carrier,)),
            native_summon_source={"ref": 4228},
        )
        self.player = SimpleNamespace(
            id=385,
            team=1,
            hp=3,
            position=(1, 0, 0),
            native_turn_suppression_bits=0,
        )
        self.fight = SimpleNamespace(
            current=self.player,
            phase="active",
            turn_id=4,
            native_start_event_delivered=True,
            actors={actor.id: actor for actor in (self.boss, self.summon, self.player)},
            native_npc_initialization_receipts={
                self.boss.id: {
                    "ref": 4231,
                    "initialized": True,
                    "resolved_states": [{"state_id": 4665}],
                },
            },
            native_summon_registrations={
                self.summon.id: {
                    "actor_id": self.summon.id,
                    "caster_id": self.boss.id,
                    "authority": {"breed_id": 4228},
                },
            },
        )
        self.entry = SimpleNamespace(manager_id=185, generic_effect=240522)
        self.original = EffectInvocation(
            240522, 1, self.boss.id, 185, (0, 0, 0), state_uid=193
        )
        self.definition = {
            "subscription": True,
            "event_global_subscription": True,
            "event_reverse_subscription": False,
            "event_caster_code": 2,
            "event_target_code": 2,
            "event_execution_count": 1,
        }
        self.effect = {
            "effect_class": 330,
            "native_target_selector": {"class": "fcE", "mask": 1},
            "children": [240521],
            "target_masks": [None, None, None, None, None, [1001, 1048], None],
        }
        self.context = dict(
            policy=TURN_BOUNDARY_POLICY,
            phase="start",
            actor_id=self.player.id,
            turn_id=self.fight.turn_id,
            event_id=1001,
        )
        self.source = NativeExternalEvent(
            185, (1001,), 61, turn_boundary_context=self.context
        )

    def execute(self, replacement=None):
        with owned_turn_recipient_scope(self.fight, self.context):
            return samarilion_start_caster(
                self.fight,
                self.source,
                entry=self.entry,
                definition=self.definition,
                effect=self.effect,
                original=self.original if replacement is None else replacement,
            )

    def test_committed_global_start_on_another_participant_selects_boss(self):
        plan = prepare_turn_delivery(
            self.fight, actor_id=385, phase="start", event_id=1001
        )
        self.assertIn((185, 61), plan.recipients)
        self.assertEqual(
            "activate",
            subscription_selection(
                masks=self.effect["target_masks"],
                event_ids=self.source.event_ids,
                channel=self.source.channel,
                global_subscription=True,
                reversed_subscription=False,
                flags=(),
                source_present=False,
            ),
        )
        original_caster, original_target = subscription_actor_ids(
            target_code=2,
            caster_code=2,
            original_caster=self.boss.id,
            original_target=self.summon.id,
            manager_actor=self.summon.id,
            source_caster=None,
            source_target=None,
            source_present=False,
        )
        self.assertEqual(self.summon.id, original_target)
        rebased_caster = self.execute()
        self.assertEqual(self.summon.id, rebased_caster)
        candidates = tuple(self.fight.actors.values())
        contexts = {
            actor.id: dict(is_amO=True, bEe=True, bcN=1, is_Qq=False, is_eHH=False)
            for actor in candidates
        }
        child = {
            "native_target_selector": {"class": "fcE", "mask": (1 << 7) | (1 << 50)}
        }
        self.assertEqual(
            (self.summon,),
            select_native_effect_targets(
                child,
                self.fight.actors[original_caster],
                self.summon.position,
                candidates,
                native_context=contexts,
            ),
        )
        self.assertEqual(
            (self.boss,),
            select_native_effect_targets(
                child,
                self.fight.actors[rebased_caster],
                self.summon.position,
                candidates,
                native_context=contexts,
            ),
        )
        criterion = 'HasWorldProperty(43, "target") or HasWorldProperty(45, "target")'
        for identities, accepted in (({43}, True), (set(), False)):
            target = ConditionActor(
                world_properties=frozenset(identities), fight_properties=frozenset()
            )
            self.assertIs(
                accepted,
                evaluate_condition(
                    criterion, ConditionContext(actors={"target": target})
                ),
            )

    def test_unmatched_listener_or_summon_keeps_native_default(self):
        self.assertIsNone(self.execute(replace(self.original, reference=240523)))
        self.assertIsNone(self.execute(replace(self.original, state_uid=192)))
        self.fight.native_summon_registrations[185]["authority"]["breed_id"] = 4231
        self.assertIsNone(self.execute())

    def test_wave_and_other_manager_keep_native_default(self):
        original = self.source
        self.source = NativeExternalEvent(185, (1048,), 61)
        self.assertIsNone(self.execute())
        self.source = replace(original, manager_actor_id=self.boss.id)
        self.assertIsNone(self.execute())


class SamarilionLinkedDamageTest(unittest.TestCase):
    def test_target_dependent_application_and_existing_context_transfer(self):
        self.exercise()
        self.exercise(force=37)

    def test_unrelated_retained_source_still_rejects_minus_two(self):
        self.exercise(state_id=4664)

    def exercise(self, force=None, state_id=4663):
        fixture = damage_fixture.DamageHandlerTests()
        fixture.setUp()
        fight, handler = fixture.fight, fixture.handler
        boss = fight.actors[-7]
        boss.hp = 1
        boss.state_ledger._entries = (
            RunningState(
                511,
                state_id,
                1,
                185,
                -7,
                -1,
                "target",
                False,
                (240519,),
                0,
                True,
                None,
            ),
        )
        linked = Actor(185, 1, (2, 0, 0), 200, 6, 3, 5, 1)
        linked.effect_stats = {92: 0, 97: 0, 100: 0, 28: 200}
        fixture.effect["effect_class"] = 2
        linked.effect_maxima = {92: 0}
        linked.effect_frozen = frozenset()
        linked.physical_radius = 0
        linked.native_summon_source = {"ref": 4228}
        fight.actors[185] = linked
        fight.native_summon_registrations = {
            185: {"actor_id": 185, "caster_id": -7, "authority": {"breed_id": 4228}}
        }
        count = []
        handler.context = lambda effect, inv: (
            count.append((inv.target_id, inv.cell))
            or DamageExecutionContext(False, True, False, True, 11, False)
        )
        reaction = NativeRedirectRunnerHandler(
            fight,
            fixture.packets,
            action_id=1,
            allocate_uid=lambda: 501,
            rng=lambda: 0.5,
            context=lambda *args: StatExecutionContext(True, True, None, False, None),
        )
        phases = []

        class Events:
            def phase(_, definition, inv, **data):
                phases.append((data["channel"], inv.target_id))
                if data["channel"] != 2:
                    return
                source = NativeEventSource(
                    uid=data["uid"],
                    generic_effect=inv.reference,
                    value=data["value"],
                    caster_id=7,
                    target_id=-7,
                    cell=inv.cell,
                    event_ids=(0, 2),
                    channel=2,
                    manager_actor_id=-7,
                    source_parent_uid=None,
                    suppresses_level_one=False,
                    suppresses_all=False,
                    suppressed=False,
                    native_events_verified=True,
                    effect_action_id=definition["effect_class"],
                    runner_modifier=data["runner_modifier"],
                )
                with final_modifier_source(source):
                    self.assertTrue(
                        reaction(
                            dict(
                                effect_class=1000,
                                parameter_count=1,
                                parameters=[-2, 0],
                                target_masks=[None] * 7,
                            ),
                            {},
                            replace(
                                inv,
                                reference=240520,
                                caster_id=185,
                                native_running_uid=None,
                                native_context_hex=None,
                                state_uid=511,
                                native_trigger_context={"uid": source.uid},
                            ),
                        )
                    )

        handler.event_lifecycle = Events()
        inv = fixture.invocation
        if force is not None:
            inv = replace(
                inv, native_context_hex=transfer_value_context(b"", force).hex()
            )
        if state_id != 4663:
            with self.assertRaisesRegex(ValueError, "requires recalculation authority"):
                handler(fixture.effect, {}, inv)
            self.assertEqual((boss.hp, linked.hp), (1, 200))
            return
        self.assertTrue(handler(fixture.effect, {}, inv))
        self.assertEqual(count, [(-7, inv.cell), (185, inv.cell)])
        amounts = [
            _identity_fields(body[19:])[4]
            for opcode, body in fixture.packets
            if opcode == 12613
        ]
        self.assertEqual(len(amounts), 1)
        if force is None:
            self.assertLess(amounts[0], 101)
        else:
            self.assertEqual(amounts[0], force)
        self.assertEqual(boss.hp, 1)
        self.assertEqual(phases, [(2, -7), (3, 185), (4, 185)])
