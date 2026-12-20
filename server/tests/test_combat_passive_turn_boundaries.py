"""Native passives across armor applications, mask cooldowns and companion turns."""

import os
import random
import struct
import unittest
from functools import partial

import test_combat_aptitude_healing_runtime as allied


@unittest.skipUnless(
    os.environ.get("WAKFU_TEST_GRANTEDCAST") == "1", "native runtime opt-in"
)
class PassiveTurnBoundaryTests(unittest.TestCase):
    fixture = allied.AptitudeHealingRuntimeTests.fixture
    setUpClass = allied.AptitudeHealingRuntimeTests.__dict__["setUpClass"]

    def start(self, breed, active, passives, *, level=200, extra_spells=(), **options):
        from wakfu_server.combat_runtime_messages import RuntimeMessages
        from wakfu_server.combat_server_spell import (
            prepare_server_turn_end,
            prepare_server_turn_start,
            server_runtime,
        )

        fight, characters, monster, decks = self.fixture(
            caster_breed=breed,
            active_spells=(active, *extra_spells),
            passive_spells=passives,
            level=level,
            **dict({"injury": 0, "caster_aptitudes": ()}, **options),
        )
        self.character, self.monsters, self.deck = (
            characters[7],
            {-7: monster},
            decks[7],
        )
        self.rng = random.Random(7)
        self.common = dict(player_characters=characters, deck_blobs=decks, rng=self.rng)

        def provider(fn):
            return partial(
                fn, self.character, self.monsters, deck_blob=self.deck, **self.common
            )

        self.runtime = RuntimeMessages(
            fight,
            turn_end_provider=provider(prepare_server_turn_end),
            turn_start_provider=provider(prepare_server_turn_start),
            expiration_runtime_factory=lambda *, action_id: server_runtime(
                self.character,
                self.monsters,
                self.deck,
                action_id=action_id,
                critical=False,
                **self.common,
            )[0],
        )
        self.assertEqual(fight.current.id, 7)

    def advance_to_owner(self):
        from tools.combat_audit_turns import advance_actual_turn

        for _ in range(8):
            advance_actual_turn(self.runtime)
            self.assertIsNone(self.runtime.awaiting_ack)
            if self.runtime.fight.current.id == 7:
                return
        self.fail("The owner did not regain control")

    def cast(self, reference, cell=None, *, require_effect=True):
        from wakfu_server.combat_los import authoritative_visible
        from wakfu_server.combat_server_spell import prepare_server_spell
        from wakfu_server.combat_spell_grant import granted_spells

        fight = self.runtime.fight
        grant = granted_spells(fight, 7).get(reference)
        uid = grant["uid"] if grant else (7 << 32) | reference
        target = fight.current.position if cell is None else cell
        tx = prepare_server_spell(
            struct.pack(">qqiih", 7, uid, *target),
            self.character,
            self.monsters,
            fight,
            3,
            self.deck,
            action_id=self.runtime.action_id + 1,
            line_of_sight=lambda a, b, state: authoritative_visible(1134, a, b, state),
            critical=False,
            **self.common,
        )
        if require_effect:
            self.assertTrue(any(tx.outcomes))
        self.runtime.fight, self.runtime.action_id = tx.fight, tx.action_id
        return tx.fight

    def test_feca_armor_passives_charge_once_or_mark_only_the_armored_ally(self):
        for passives in ((), (7004,), (6998,)):
            with self.subTest(passives=passives):
                # At level 90 both grants fit below the recipient's armor cap.
                self.start(1, 6973, passives, level=90)
                cell = self.runtime.fight.actors[8].position
                wp = self.runtime.fight.current.effect_stats[4]
                enhanced = 7004 in passives
                for count in (1, 2):
                    if count == 2:
                        self.advance_to_owner()
                    fight = self.cast(6973, cell)
                    self.assertEqual(
                        fight.actors[8].effect_stats[97],
                        count * (218 if enhanced else 109),
                    )
                    self.assertEqual(
                        fight.current.effect_stats[4], wp - count * int(enhanced)
                    )
                    self.assertEqual(fight.current.effect_stats[120], 0)
                    self.assertEqual(fight.current.effect_stats[121], 0)
                    marked = {
                        (actor.id, state.level)
                        for actor in fight.actors.values()
                        for state in actor.state_ledger.entries
                        if state.reference == 6485
                    }
                    self.assertEqual(marked, {(8, 1)} if 6998 in passives else set())

    def test_unique_armor_doubles_the_first_grant_and_halves_the_next(self):
        for passives, amounts in (((), (129, 258)), ((7099,), (258, 322))):
            with self.subTest(passives=passives):
                self.start(14, 7072, passives, level=60)
                cell = self.runtime.fight.actors[8].position
                for index, expected in enumerate(amounts):
                    if index:
                        self.advance_to_owner()
                    fight = self.cast(7072, cell)
                    self.assertEqual(fight.actors[8].effect_stats[97], expected)
                    self.assertEqual(fight.actors[8].effect_stats[121], 0)
                    self.assertEqual(fight.actors[9].effect_stats[97], 0)

    def test_full_ally_does_not_leave_armor_modifiers_or_charge_extra_wp(self):
        for breed, passive, spell in ((1, 7004, 6973), (14, 7099, 7072)):
            with self.subTest(passive=passive):
                self.start(breed, spell, (passive,))
                cell = self.runtime.fight.actors[8].position
                filled = self.cast(spell, cell)
                self.assertEqual(filled.actors[8].effect_stats[97], 1025)
                self.advance_to_owner()
                before = self.runtime.fight.current
                capped = self.cast(spell, cell, require_effect=False)
                self.assertLess(capped.current.ap, before.ap)
                self.assertEqual(capped.current.effect_stats[4], before.effect_stats[4])
                self.assertEqual(capped.actors[8].effect_stats[97], 1025)
                for key in (7, 8):
                    self.assertEqual(capped.actors[key].effect_stats[120], 0)
                    self.assertEqual(capped.actors[key].effect_stats[121], 0)

    def test_marrow_bone_takes_the_bite_and_heals_only_its_neighbors(self):
        from tools.combat_audit_turns import advance_actual_turn
        from wakfu_server.combat_protocol_reconstruction import decode_packet
        from wakfu_server.health import maximum

        self.start(
            7,
            6327,
            (),
            extra_spells=(630,),
            injury=500,
            caster_character=dict(
                id=7,
                account_id=3,
                map_id=1134,
                breed=7,
                level=200,
                hp=maximum(7, 200) - 500,
                builds={},
                inventory_items=[],
                account_quest_items=[dict(account_id=3, reference=26348, quantity=1)],
            ),
            second_player_position=(-7, -8, -1),
            enemy_position=(-6, -7, -1),
        )
        # Wound the enemy first. The bone blocks the line of sight once placed.
        injured = self.cast(630, (-6, -7, -1))
        cell = (-7, -7, -1)
        placed = self.cast(6327, cell)
        (bone,) = placed.actors.keys() - injured.actors.keys()
        initial = {key: actor.hp for key, actor in placed.actors.items()}
        packets = advance_actual_turn(self.runtime)
        self.assertIsNone(self.runtime.awaiting_ack)
        final = self.runtime.fight.actors
        self.assertEqual(final[bone].hp, initial[bone] - 60)
        # Actor 9 touches the owner, but is diagonal to the bone.
        self.assertEqual(final[9].hp, initial[9])
        for key in (7, 8, -7):
            self.assertGreater(final[key].hp, initial[key])
        effects = [
            decode_packet(opcode, body)["effect"]
            for opcode, body in packets
            if opcode == 12613
        ]
        self.assertEqual(
            [
                (row["caster"], row["target"], row["value"], row["cell"])
                for row in effects if row["definition"] == 243482
            ],
            [(7, bone, 60, cell)],
        )
        self.assertCountEqual(
            [row["cell"] for row in effects if row["definition"] == 243484],
            [(-7, -8, -1), (-7, -6, -1), (-6, -7, -1), (-8, -7, -1)],
        )
        self.assertCountEqual(
            [
                (row["caster"], row["target"], row["value"])
                for row in effects if row["definition"] == 243483
            ],
            [(7, key, final[key].hp - initial[key]) for key in (7, 8, -7)],
        )

    def test_fortification_on_owned_banner_converts_critical_and_heals_on_block(self):
        from tools.combat_audit_turns import advance_actual_turn
        from wakfu_server.combat_diagnostics import combat_diagnostic_scope
        from wakfu_server.combat_npc_spell import prepare_npc_spell

        for passives in ((8413,), (8413, 8419)):
            with self.subTest(passives=passives):
                self.start(
                    8,
                    4781,
                    passives,
                    injury=250,
                    caster_aptitudes=((18, 20),),
                    enemy_position=(-9, -7, -1),
                )
                placed = self.cast(8405, (-8, -8, -1))
                self.assertTrue(
                    any(
                        row["reference"] == 2042
                        and row["owner_id"] == 7
                        and tuple(row["cell"]) == placed.current.position
                        for row in placed.native_effect_areas.values()
                    )
                )
                self.assertEqual(
                    (placed.current.effect_stats[9], placed.current.effect_stats[87]),
                    (18, 0),
                )
                advance_actual_turn(self.runtime)
                fight = self.runtime.fight
                self.assertEqual(fight.current.id, -7)
                owner = fight.actors[7]
                enabled = 8419 in passives
                self.assertEqual(
                    (owner.effect_stats[9], owner.effect_stats[87]),
                    (9, 9) if enabled else (18, 0),
                )
                trace = []
                with combat_diagnostic_scope(
                    lambda **row: trace.append(row), limit=4096
                ):
                    hit = prepare_npc_spell(
                        fight,
                        dict(
                            type="cast",
                            spellId=7962,
                            level=1,
                            targetId=7,
                            target=owner.position,
                        ),
                        self.character,
                        self.monsters,
                        self.deck,
                        action_id=self.runtime.action_id + 1,
                        **dict(self.common, rng=random.Random(2)),
                    )
                healed = any(
                    row.get("effect_reference") == 398386
                    and row.get("status") == "completed"
                    for row in trace
                )
                self.assertEqual(healed, enabled)
                if enabled:
                    self.assertGreater(hit.fight.actors[7].hp, owner.hp)
                else:
                    self.assertLess(hit.fight.actors[7].hp, owner.hp)

    def assert_mask_rejected(self, reference, message="interval has not elapsed"):
        from wakfu_server.fight_checkpoint_store import snapshot

        before = snapshot(self.runtime.fight), self.rng.getstate()
        with self.assertRaisesRegex(ValueError, message):
            self.cast(reference)
        self.assertEqual((snapshot(self.runtime.fight), self.rng.getstate()), before)

    def test_carnival_shares_four_turn_interval_across_free_masks(self):
        for passives, first, other in (
            ((7098,), 7081, 7082),
            ((7098, 7104), 7082, 7226),
        ):
            with self.subTest(passives=passives):
                self.start(14, 7066, passives)
                wp = self.runtime.fight.current.effect_stats[4]
                masked = self.cast(first)
                self.assertEqual(masked.current.effect_stats[4], wp)
                self.assertIn(
                    6648, {s.reference for s in masked.current.state_ledger.entries}
                )
                self.assert_mask_rejected(first)
                self.assert_mask_rejected(other)
                for _ in range(3):
                    self.advance_to_owner()
                    self.assert_mask_rejected(other)
                self.assert_mask_rejected(7083)
                self.advance_to_owner()
                self.assertEqual(self.runtime.fight.native_table_turn, 5)
                self.assertEqual(self.cast(other).current.effect_stats[4], wp)
                self.assert_mask_rejected(first)

    def test_masks_without_carnival_pay_wp_and_keep_independent_limits(self):
        self.start(14, 7066, ())
        wp = self.runtime.fight.current.effect_stats[4]
        self.assertEqual(self.cast(7081).current.effect_stats[4], wp - 1)
        self.assert_mask_rejected(7081, "maximum casts per turn")
        self.assertEqual(self.cast(7082).current.effect_stats[4], wp - 2)
        self.advance_to_owner()
        wp = self.runtime.fight.current.effect_stats[4]
        self.assertEqual(self.cast(7081).current.effect_stats[4], wp - 1)

    def test_den_swaps_only_the_marked_dog_at_each_turn_end(self):
        from tools.combat_audit_turns import advance_actual_turn
        from wakfu_server.combat_qi_fight import current_registry

        for passives in ((), (6271,)):
            with self.subTest(passives=passives):
                self.start(15, 6258, passives)
                team = set(self.runtime.fight.actors)
                summoned = self.cast(6286, (-8, -8, -1))
                (dog,) = set(summoned.actors) - team
                self.assertIn(
                    (7529, 7, dog),
                    {
                        (s.reference, s.caster_id, s.target_id)
                        for s in summoned.actors[dog].state_ledger.entries
                    },
                )
                positions = {key: row.position for key, row in summoned.actors.items()}
                expected = positions.copy()
                if passives:
                    expected[7], expected[dog] = positions[dog], positions[7]

                def check_turn(cells):
                    advance_actual_turn(self.runtime)
                    self.assertIsNone(self.runtime.awaiting_ack)
                    fight = self.runtime.fight
                    self.assertEqual(
                        {key: row.position for key, row in fight.actors.items()}, cells
                    )
                    board = current_registry(fight).snapshot()
                    for key in (7, dog):
                        self.assertIn(
                            fight.actors[key].native_obstacle_id,
                            board.U(*cells[key][:2]),
                        )
                    return fight.current.id

                self.assertEqual(check_turn(expected), dog)
                self.assertNotEqual(check_turn(positions), dog)
