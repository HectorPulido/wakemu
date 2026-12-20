"""Exercise the actions after a heal or revival through owned combat turns."""

import os
import random
import struct
import unittest


@unittest.skipUnless(
    os.environ.get("WAKFU_TEST_GRANTEDCAST") == "1", "native runtime opt-in"
)
class HealingFollowupTests(unittest.TestCase):
    def test_super_coney_reuses_same_cell_after_damage_ko(self):
        from test_aniripsa_grant_summon_pipeline import AniripsaGrantSummonPipelineTests
        from wakfu_server.combat_server_spell import prepare_server_spell
        from wakfu_server.combat_summon import fresh_summon_slot_owned
        from wakfu_server.combat_summon_retirement import retired_summon_ids

        helper = AniripsaGrantSummonPipelineTests()
        fixture = helper.fixture(
            passives=(7991,), caster_aptitudes=((26, 40), (23, 10), (13, 49), (2, 1))
        )
        cell = (-8, -6, -1)

        def super_coney(fight):
            living = [
                actor
                for actor in fight.actors.values()
                if actor.hp > 0 and getattr(actor, "native_summon_source", None)
            ]
            self.assertEqual(len(living), 1)
            summon = living[0]
            self.assertEqual(summon.native_summon_source["ref"], 1775)
            self.assertEqual(summon.position, cell)
            self.assertTrue(fresh_summon_slot_owned(fight, summon))
            self.assertEqual(fight.order.count(summon.id), 1)
            return summon.id

        fight = helper.cast(fixture, 7978, cell).fight
        original = super_coney(fight)
        character, monster, _, deck, rng = fixture
        for action in range(3, 9):
            attack = prepare_server_spell(
                struct.pack(">qqiih", 7, (7 << 32) | 630, *cell),
                character,
                {-7: monster},
                fight,
                3,
                deck,
                action_id=action,
                line_of_sight=lambda *args: True,
                critical=False,
                rng=rng,
            )
            fight = attack.fight
            if not fight.actors[original].hp:
                break
        self.assertIn(original, retired_summon_ids(fight))
        self.assertNotIn(original, fight.order)
        self.assertTrue(
            any(
                row["actor_id"] == original and row["ko_event_id"] == 1010
                for row in fight.native_death_event_deliveries.values()
            )
        )
        fixture = helper.adopt(fixture, fight)
        for action in range(9, 19):
            helper.next_player_turn(fight, fixture)
            try:
                restored = helper.cast(fixture, 7978, cell, action_id=action).fight
            except ValueError as exc:
                if "cast interval" not in str(exc):
                    raise
                continue
            self.assertNotEqual(super_coney(restored), original)
            self.assertNotIn(original, restored.order)
            break
        else:
            self.fail("Coney never became available again")

    def test_next_legal_heart_cannot_heal_the_same_blood_damage_again(self):
        from test_aniripsa_grant_summon_pipeline import AniripsaGrantSummonPipelineTests
        from test_combat_spell_transaction import SpellTransactionTests
        from test_sacrier_threshold_pipeline import SacrierThresholdPipelineTests
        from wakfu_server.combat_server_spell import prepare_server_initialization
        from wakfu_server.spells import encode_deck

        character, monster, fight = SpellTransactionTests().native_server_fixture(
            11, 20, native_qi=True, target_distance=1, target_hp=2000
        )
        deck, rng = encode_deck([5028]), random.Random(7)
        fight, _ = prepare_server_initialization(
            character,
            {-7: monster},
            fight,
            3,
            deck,
            action_id=1,
            rng=rng,
            fight_start=True,
        )
        helper = SacrierThresholdPipelineTests()
        turns = AniripsaGrantSummonPipelineTests()
        initial = character, monster, fight, deck, rng
        blood = helper.cast(initial, 5028).fight
        self.assertLess(blood.actors[-7].hp, fight.actors[-7].hp)
        self.assertLess(blood.actors[7].hp, fight.actors[7].hp)
        self.assertIn(4840, helper.states(blood.actors[7]))
        restored = helper.cast(
            turns.adopt(initial, blood), 6065, action_id=3, self_target=True
        ).fight
        self.assertGreater(restored.actors[7].hp, blood.actors[7].hp)
        self.assertGreater(restored.actors[7].effect_stats[97], 0)
        self.assertNotIn(4840, helper.states(restored.actors[7]))
        fixture = turns.adopt(initial, restored)
        for action in range(4, 14):
            turns.next_player_turn(restored, fixture)
            try:
                again = helper.cast(fixture, 6065, action_id=action, self_target=True)
            except ValueError as exc:
                if "cast interval" not in str(exc):
                    raise
                continue
            self.assertLess(restored.actors[7].hp, restored.actors[7].max_hp)
            self.assertEqual(again.fight.actors[7].hp, restored.actors[7].hp)
            break
        else:
            self.fail("Heart never became available again")

    def test_resurrected_ally_can_move_and_second_ko_is_sent_once(self):
        from test_combat_resurrection_runtime import ResurrectionRuntimeTests
        from tools.combat_audit_turns import advance_actual_turn
        from wakfu_server.combat_death import newly_registered_death_messages
        from wakfu_server.combat_runtime_messages import RuntimeMessages

        helper = ResurrectionRuntimeTests()
        fixture = helper.fixture()
        runtime = RuntimeMessages(fixture[0])

        def knock_out(action):
            start = runtime.fight.events[-1]["sequence"]
            for offset in range(100):
                runtime.fight, _ = helper.damage(
                    runtime.fight, *fixture[1:], action + offset
                )
                if runtime.fight.actors[8].hp == 0:
                    break
            packets = newly_registered_death_messages(runtime, after_sequence=start)
            self.assertEqual(
                [
                    struct.unpack(">qB", body[-9:])
                    for op, body in packets
                    if op == 12727
                ],
                [(8, 0)],
            )
            self.assertFalse(
                newly_registered_death_messages(runtime, after_sequence=start)
            )

        knock_out(4)
        result = helper.resurrect(fixture, runtime.fight, action_id=104)
        runtime.fight = result.fight
        runtime.prepare_delivery(result.packets)
        for _ in range(12):
            if runtime.fight.current.id == 8:
                break
            advance_actual_turn(runtime)
        self.assertEqual(runtime.fight.current.id, 8)
        actor = runtime.fight.actors[8]
        home, mp = actor.position, actor.mp
        runtime.fight.move(4, 8, [(-7, -6, -1)])
        self.assertNotEqual(actor.position, home)
        self.assertEqual(actor.mp, mp - 1)
        runtime.fight.move(4, 8, [home])
        advance_actual_turn(runtime)
        knock_out(105)
