"""Paid Sram and Feca casts across player and native enemy turns."""

import os
import random
import struct
import unittest


@unittest.skipUnless(
    os.environ.get("WAKFU_TEST_GRANTEDCAST") == "1", "native runtime opt-in"
)
class SramFecaTurnTests(unittest.TestCase):
    def start(self, breed, spell, distance, *, passives=(), **enemy_setup):
        from test_combat_spell_transaction import SpellTransactionTests
        from wakfu_server.combat_native_death_status import (
            initialize_fresh_bje_death_status,
        )
        from wakfu_server.combat_runtime_messages import RuntimeMessages
        from wakfu_server.combat_server_spell import (
            prepare_server_initialization,
            prepare_server_turn_end,
            prepare_server_turn_start,
            server_runtime,
        )
        from wakfu_server.spells import encode_deck

        self.character, monster, fight = SpellTransactionTests().native_server_fixture(
            breed,
            200,
            native_qi=True,
            target_hp=1000,
            target_distance=distance,
            variation_seed=17,
            compact=True,
            **enemy_setup,
        )
        enemy = fight.actors[-7]
        if not hasattr(enemy, "native_death_status"):
            initialize_fresh_bje_death_status(enemy)
        self.enemies = {-7: dict(monster, level=enemy.effective_level)}
        self.deck = encode_deck([spell], passives)
        self.rng = random.Random(17)
        fight, _ = prepare_server_initialization(
            self.character,
            self.enemies,
            fight,
            3,
            self.deck,
            action_id=1,
            rng=self.rng,
            fight_start=True,
        )
        self.runtime = RuntimeMessages(
            fight,
            turn_end_provider=lambda state, **kw: prepare_server_turn_end(
                self.character, self.enemies, state, self.deck, rng=self.rng, **kw
            ),
            turn_start_provider=lambda state, **kw: prepare_server_turn_start(
                self.character,
                self.enemies,
                state,
                self.deck,
                rng=self.rng,
                area_callbacks=True,
                **kw
            ),
            expiration_runtime_factory=lambda *, action_id: server_runtime(
                self.character,
                self.enemies,
                self.deck,
                action_id=action_id,
                critical=False,
                rng=self.rng,
            )[0],
        )
        self.runtime.tactical_encounter_id = "sram-feca-turns"

    def cast(self, reference, target):
        from wakfu_server.combat_los import authoritative_visible
        from wakfu_server.combat_server_spell import prepare_server_spell
        from wakfu_server.combat_spell_grant import granted_spells

        fight = self.runtime.fight
        uid = (
            granted_spells(fight, 7)[reference]["uid"]
            if reference in (4604, 5182)
            else (7 << 32) | reference
        )
        tx = prepare_server_spell(
            struct.pack(">qqiih", 7, uid, *target),
            self.character,
            self.enemies,
            fight,
            3,
            self.deck,
            action_id=self.runtime.action_id + 1,
            line_of_sight=lambda a, b, state: authoritative_visible(1134, a, b, state),
            critical=False,
            rng=self.rng,
        )
        self.runtime.fight = tx.fight
        self.runtime.action_id = tx.action_id
        return tx.fight

    def advance(self, expected):
        from tools.combat_audit_turns import advance_actual_turn

        advance_actual_turn(self.runtime)
        self.assertIsNone(self.runtime.awaiting_ack)
        self.assertEqual(self.runtime.fight.current.id, expected)
        return self.runtime.fight

    def oracle(self):
        from wakfu_server.wakia_bridge.wakfu_ai.native.native_oracle import NativeOracle

        return NativeOracle(
            self.runtime,
            characters={7: self.character},
            monsters=self.enemies,
            decks={7: self.deck},
            excluded_decks={7: []},
            viewer_id=7,
            flags=dict(native_area_callbacks=True),
        )

    def test_two_hidden_steps_then_estafa_restores_enemy_observation(self):
        from wakfu_server.combat_area_transaction import prepare_area_movement
        from wakfu_server.combat_movement_runtime import apply_client
        from wakfu_server.combat_snapshot_wire import snapshot_characteristics
        from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot import (
            build_snapshot,
        )

        self.start(4, 4579, 3)
        hidden = self.cast(4604, self.runtime.fight.current.position)
        self.assertEqual(hidden.actors[7].effect_stats[4], 4)
        mp = hidden.actors[7].mp
        body = struct.pack(">qiihiih", 7, -7, -7, -1, -6, -7, -1)
        apply_client(
            self.runtime,
            3,
            body,
            snapshot_characteristics,
            area_provider=lambda state, **kw: prepare_area_movement(
                self.character, self.enemies, state, self.deck, rng=self.rng, **kw
            ),
        )
        moved = self.runtime.fight.current
        self.assertEqual((moved.position, moved.mp), ((-6, -7, -1), mp - 2))
        self.advance(-7)
        self.assertEqual(
            {a["id"] for a in build_snapshot(self.oracle())["board"]["actors"]}, {-7}
        )
        fight = self.advance(7)
        self.assertIn(5, fight.current.native_fight_property_counts)
        revealed = self.cast(4579, fight.actors[-7].position)
        self.assertEqual(revealed.actors[-7].hp, 879)
        self.assertNotIn(5, revealed.current.native_fight_property_counts)
        self.assertNotIn(
            3129, {s.reference for s in revealed.current.state_ledger.entries}
        )
        self.advance(-7)
        self.assertEqual(
            {a["id"] for a in build_snapshot(self.oracle())["board"]["actors"]}, {-7, 7}
        )
        self.advance(7)

    def test_estafa_hemophilia_ticks_once_without_revealing_invisible_sram(self):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot import (
            build_snapshot,
        )

        def states(actor):
            return {s.reference: s.level for s in actor.state_ledger.entries}

        for passives, hidden in (((), False), ((4610,), False), ((4610,), True)):
            with self.subTest(passives=passives, hidden=hidden):
                self.start(
                    4, 4579, 1, passives=passives, target_ref=1152, target_level=69
                )
                target = self.runtime.fight.actors[-7].position
                hit = self.cast(4579, target)
                self.assertEqual(states(hit.actors[-7])[3125], 10)
                hp = hit.actors[-7].hp
                if hidden:
                    self.cast(4604, hit.current.position)
                self.assertEqual(self.runtime.fight.actors[-7].hp, hp)
                enemy = self.advance(-7).current
                self.assertEqual(enemy.hp, hp - (170 if passives else 0))
                if passives:
                    self.assertNotIn(3125, states(enemy))
                    self.assertEqual(states(enemy)[9184], 80)
                else:
                    self.assertNotIn(9184, states(enemy))
                board = build_snapshot(self.oracle())["board"]
                self.assertEqual(
                    {a["id"] for a in board["actors"]}, {-7} if hidden else {-7, 7}
                )
                remaining = enemy.hp
                self.assertEqual(self.advance(7).actors[-7].hp, remaining)
                self.assertEqual(self.advance(-7).current.hp, remaining)

    def test_repulsion_moves_enemy_once_and_allows_crossing_again(self):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot import (
            build_snapshot,
        )

        self.start(4, 4579, 4)
        owner = self.runtime.fight.current.position
        placed = self.cast(5182, (-6, -7, -1))
        self.assertEqual(
            [a["reference"] for a in placed.native_effect_areas.values()], [778]
        )
        self.assertEqual((placed.current.ap, placed.current.effect_stats[4]), (4, 5))
        self.advance(-7)
        observer = self.oracle()
        self.assertEqual(
            observer.unobserved_areas(self.runtime),
            frozenset(self.runtime.fight.native_effect_areas),
        )
        board = build_snapshot(observer)["board"]
        entrance = next(c["id"] for c in board["cells"] if c["xyz"] == [-5, -7, -1])
        self.assertNotIn(entrance, {risk["cell"] for risk in board["movementDanger"]})

        def walk(path):
            self.runtime, packets, _ = self.oracle().preview(
                self.runtime, dict(type="move", path=path), forecast=False
            )
            self.assertEqual(self.runtime.fight.actors[7].position, owner)
            self.assertFalse(self.runtime.fight.native_effect_areas)
            return [op for op, _ in packets]

        self.assertIn(13560, walk([[-5, -7, -1]]))
        self.assertEqual(self.runtime.fight.current.position, (-3, -7, -1))
        self.assertEqual(walk([[-4, -7, -1], [-5, -7, -1]]), [13624])
        self.assertEqual(self.runtime.fight.current.position, (-5, -7, -1))
        self.assertEqual(self.runtime.fight.current.mp, 0)

    def test_feca_cross_expires_before_next_enemy_turn(self):
        from wakfu_server.combat_effect_area import native_effect_areas
        from wakfu_server.combat_effect_area_geometry import registered_area_cells

        self.start(1, 6967, 3)
        cast = self.cast(6967, (-6, -7, -1))
        self.assertEqual((cast.current.ap, cast.current.effect_stats[4]), (1, 4))
        glyph = next(
            a for a in cast.native_effect_areas.values() if a["reference"] == 1474
        )
        self.assertEqual(
            set(
                registered_area_cells(
                    native_effect_areas()["1474"], glyph["cell"], glyph["direction"]
                )
            ),
            {(-7, -7), (-6, -8), (-6, -7), (-6, -6), (-5, -7)},
        )
        self.assertEqual(cast.actors[-7].hp, 1000)
        self.assertEqual(self.advance(-7).current.hp, 855)
        expired = self.advance(7)
        self.assertFalse(expired.native_effect_areas)
        self.assertFalse(expired.native_owned_area_effects)
        self.assertEqual(self.advance(-7).current.hp, 855)
