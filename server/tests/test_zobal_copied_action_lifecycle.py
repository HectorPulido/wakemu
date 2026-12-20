"""Actual Zobal8559 creation, allocated attack and isolated PA death lifecycle."""
import os
import random
import struct
import unittest
from copy import deepcopy
from functools import partial

import test_combat_aptitude_healing_runtime as allied_fixture
from wakfu_server.combat_server_spell import (
    prepare_server_spell,
    prepare_server_turn_end,
    prepare_server_turn_start,
    server_runtime,
)
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_spell_grant_book import grant_record
from wakfu_server.combat_summon_spellbook import actor_action_book
from wakfu_server.combat_summon_retirement import retired_summon_ids
from wakfu_server.fight_checkpoint_store import snapshot


@unittest.skipUnless(
    os.environ.get("WAKFU_TEST_GRANTEDCAST") == "1", "native runtime opt-in"
)
class ZobalCopiedActionLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        allied_fixture.AptitudeHealingRuntimeTests.setUpClass()

    def fixture(self, active_spells=(7066,)):
        helper = allied_fixture.AptitudeHealingRuntimeTests()
        helper.active_retained_metadata = (
            allied_fixture.AptitudeHealingRuntimeTests.active_retained_metadata
        )
        fight, characters, monster, decks = helper.fixture(
            active_spells=active_spells,
            caster_breed=14,
            level=200,
            injury=0,
            caster_aptitudes=(),
            compact_arena=False,
            enemy_position=(-6, -7, -1),
            second_player_position=(-9, -7, -1),
        )
        # eZw serializes the actual class source character name. The allied
        # healing fixture deliberately omits presentation-only names.
        for identity, name in (
            (7, "Zobal copy owner"),
            (8, "Foreign owner"),
            (9, "Second ally"),
        ):
            characters[identity]["name"] = name
            # Connected character appearance is input to the ordinary entity
            # encoder; native_class_copy_model derives its actual model proof.
            characters[identity]["appearance"] = {"sex": 0, "clothIndex": 0}
        return fight, characters, monster, decks

    def reach(self, fight, characters, monster, decks, identity):
        from combat_audit_turns import advance_actual_turn

        kwargs = dict(
            player_characters=characters, deck_blobs=decks, rng=random.Random(17)
        )
        runtime = RuntimeMessages(
            fight,
            turn_end_provider=partial(
                prepare_server_turn_end,
                characters[7],
                {-7: monster},
                deck_blob=decks[7],
                **kwargs
            ),
            turn_start_provider=partial(
                prepare_server_turn_start,
                characters[7],
                {-7: monster},
                deck_blob=decks[7],
                **kwargs
            ),
            expiration_runtime_factory=lambda *, action_id: server_runtime(
                characters[7],
                {-7: monster},
                decks[7],
                action_id=action_id,
                critical=False,
                **kwargs
            )[0],
        )
        for _ in range(32):
            if runtime.fight.current.id == identity and runtime.awaiting_ack is None:
                return runtime.fight
            advance_actual_turn(runtime)
        self.fail("Actual copied actor turn not reached")

    def cast(
        self,
        fight,
        characters,
        monster,
        decks,
        actor_id,
        uid,
        target,
        action,
        *,
        critical=False
    ):
        original = snapshot(fight)
        tx = prepare_server_spell(
            struct.pack(">qqiih", actor_id, uid, *target),
            characters[7],
            {-7: monster},
            fight,
            characters[7]["account_id"],
            decks[7],
            action_id=action,
            line_of_sight=lambda *args: True,
            critical=critical,
            rng=random.Random(17),
            player_characters=characters,
            deck_blobs=decks,
        )
        self.assertEqual(snapshot(fight), original)
        return tx

    def create(self, active_spells=(7066,)):
        from class_spell_eligible_targets import eligible_cast_targets

        fight, characters, monster, decks = self.fixture(active_spells)
        fight = self.reach(fight, characters, monster, decks, 7)
        grant = grant_record(fight, 7, 8559)
        self.assertIsNotNone(grant, "Actual native Ready must grant8559")
        _, adapter = server_runtime(
            characters[7],
            {-7: monster},
            decks[7],
            action_id=20,
            critical=False,
            player_characters=characters,
            deck_blobs=decks,
        )
        eligible = eligible_cast_targets(
            fight,
            characters[7],
            decks[7],
            grant["uid"],
            adapter=adapter,
            line_of_sight=lambda *args: True,
            actor_id=7,
            limit=128,
            maximum_eligible=16,
        )["eligible"]
        self.assertTrue(eligible)
        enemy = fight.actors[-7]
        target = min(
            (tuple(row["target"]) for row in eligible),
            key=lambda cell: abs(cell[0] - enemy.position[0])
            + abs(cell[1] - enemy.position[1]),
        )
        foreign_before = snapshot(fight)["actors"]["8"]
        tx = self.cast(fight, characters, monster, decks, 7, grant["uid"], target, 21)
        fresh = set(tx.fight.actors) - set(fight.actors)
        self.assertEqual(len(fresh), 1)
        clone_id = fresh.pop()
        clone = tx.fight.actors[clone_id]
        self.assertIsNotNone(getattr(clone, "native_copy_pa_source", None))
        self.assertEqual(snapshot(tx.fight)["actors"]["8"], foreign_before)
        return tx.fight, characters, monster, decks, clone_id

    def test_actual_allocated_7066_pays_three_ap_and_damages_exact_enemy(self):
        fight, characters, monster, decks, clone_id = self.create()
        fight = self.reach(fight, characters, monster, decks, clone_id)
        clone = fight.actors[clone_id]
        book = actor_action_book(clone)
        action = next(row for row in book["actions"] if row["reference"] == 7066)
        self.assertNotEqual(action["uid"], (7 << 32) | 7066)
        self.assertNotEqual(action["uid"], (clone_id << 32) | 7066)
        enemy_before = fight.actors[-7].hp
        owner_before = fight.actors[7].hp
        foreign_before = snapshot(fight)["actors"]["8"]
        tx = self.cast(
            fight,
            characters,
            monster,
            decks,
            clone_id,
            action["uid"],
            fight.actors[-7].position,
            40,
        )
        self.assertEqual(tx.plan["costs"]["ap"], 3)
        self.assertEqual(tx.plan["costs"]["mp"], 0)
        self.assertEqual(tx.plan["costs"]["wp"], 0)
        self.assertEqual(tx.fight.actors[clone_id].ap, clone.ap - 3)
        self.assertLess(tx.fight.actors[-7].hp, enemy_before)
        self.assertEqual(tx.fight.actors[7].hp, owner_before)
        self.assertEqual(snapshot(tx.fight)["actors"]["8"], foreign_before)
        animation = next(body for opcode, body in tx.packets if opcode == 12588)
        self.assertEqual(
            struct.unpack_from(">qih", animation, 20),
            (action["uid"], 7066, action["level"]),
        )

    def test_copy_pays_entrechoque_after_attack_without_mutating_owner_wp(self):
        from wakfu_server.combat_copied_pa import copied_raw_current
        from wakfu_server.combat_snapshot_wire import snapshot_characteristics

        fight, characters, monster, decks, clone_id = self.create((7066, 7067, 7084))
        fight = self.reach(fight, characters, monster, decks, clone_id)
        uids = {
            row["reference"]: row["uid"]
            for row in actor_action_book(fight.current)["actions"]
        }

        def attack(before, spell, action, target):
            return self.cast(
                before,
                characters,
                monster,
                decks,
                clone_id,
                uids[spell],
                target,
                action,
            )

        adjacent = fight.actors[-7].position
        fight = attack(fight, 7066, 40, adjacent).fight
        for followup in (False, True):
            with self.subTest(after_second_attack=followup):
                # Use the same adjacent cell for the optional second attack.
                before = attack(fight, 7067, 41, adjacent).fight if followup else fight
                caster = before.actors[clone_id]
                owner_wp = before.actors[7].effect_stats[4]
                before_wp = copied_raw_current(caster, 4)
                tx = attack(before, 7084, 42, before.actors[-7].position)
                paid = tx.fight.actors[clone_id]
                self.assertEqual(tx.plan["costs"]["wp"], 1)
                self.assertEqual(copied_raw_current(paid, 4), before_wp - 1)
                self.assertEqual(paid.effect_stats[4], before_wp - 1)
                self.assertEqual((paid.ap, paid.mp), (caster.ap, caster.mp))
                self.assertEqual(tx.fight.actors[7].effect_stats[4], owner_wp)
                self.assertIn(
                    (9246, 50),
                    {
                        (s.reference, s.level)
                        for s in tx.fight.actors[-7].state_ledger.entries
                    },
                )
                self.assertTrue(snapshot_characteristics(paid))

    def test_copied_7071_heals_only_chosen_ally_or_damages_only_chosen_enemy(self):
        from wakfu_server.combat_diagnostics import combat_diagnostic_scope
        from wakfu_server.combat_hp_raw import set_hp_raw_current

        fight, characters, monster, decks, clone_id = self.create((7071,))
        fight = self.reach(fight, characters, monster, decks, clone_id)
        uid = next(
            row["uid"]
            for row in actor_action_book(fight.current)["actions"]
            if row["reference"] == 7071
        )
        # A full-health bystander would hide an unintended extra heal.
        for identity in (7, 8, 9, clone_id):
            actor = fight.actors[identity]
            set_hp_raw_current(actor, actor.hp - 200)
        for critical, target, effect, delta in (
            (False, 7, 307523, 30),
            (False, 8, 307523, 34),
            (False, -7, 307522, -72),
            (True, 7, 307525, 37),
            (True, 8, 307525, 41),
            (True, -7, 307524, -90),
        ):
            with self.subTest(target=target, critical=critical):
                trace = []
                with combat_diagnostic_scope(lambda **row: trace.append(row)):
                    tx = self.cast(
                        fight,
                        characters,
                        monster,
                        decks,
                        clone_id,
                        uid,
                        fight.actors[target].position,
                        40,
                        critical=critical,
                    )
                self.assertEqual(tx.fight.current.ap, fight.current.ap - 2)
                self.assertEqual(
                    [
                        (row["effect_reference"], row["caster_id"], row["target_id"])
                        for row in trace
                        if row.get("effect_reference")
                        in (307522, 307523, 307524, 307525)
                        and row.get("status") == "completed"
                    ],
                    [(effect, clone_id, target)],
                )
                for identity, actor in fight.actors.items():
                    self.assertEqual(
                        tx.fight.actors[identity].hp - actor.hp,
                        delta if identity == target else 0,
                        identity,
                    )

    def test_actual_copy_retirement_isolated_under_trusted_pa_death_stress(self):
        from wakfu_server.combat_hp_raw import hp_raw_current
        from wakfu_server.combat_cast import resolve_owned_spell_action

        fight, characters, monster, decks, clone_id = self.create()
        clone = fight.actors[clone_id]
        action = next(
            row
            for row in actor_action_book(clone)["actions"]
            if row["reference"] == 7066
        )
        for victim in (clone_id, 7):
            with self.subTest(victim=victim):
                preview = deepcopy(fight)
                foreign_before = snapshot(preview)["actors"]["8"]
                # Explicit PA lifecycle stress, not a claim an enemy spell killed
                # the copy. Creation and its allocated attack use real spells.
                with preview.effect_resolution():
                    preview.apply_effect_damage(
                        -7, victim, hp_raw_current(preview.actors[victim])
                    )
                self.assertEqual(snapshot(preview)["actors"]["8"], foreign_before)
                self.assertIn(clone_id, retired_summon_ids(preview))
                self.assertNotIn(clone_id, preview.order)
                self.assertEqual(preview.actors[clone_id].native_obstacle_id, -1)
                with self.assertRaises(ValueError):
                    resolve_owned_spell_action(
                        dict(actor_id=clone_id, spell_uid=action["uid"]),
                        characters[7],
                        preview,
                        characters[7]["account_id"],
                        decks[7],
                    )
                cascade = [
                    (event["source_id"], event["target_id"])
                    for event in preview.events
                    if event["kind"] == "owner_death_hp_minimum_update"
                ]
                self.assertEqual(cascade, [(7, clone_id)] if victim == 7 else [])
                if victim == 7:
                    # Wakemu retires dependent summons on settled owner KO.
                    # The owner still has reversible OFF_PLAY status.
                    from wakfu_server.combat_global_pv_collections import (
                        global_fighter_guards,
                    )

                    self.assertEqual(
                        global_fighter_guards(preview, 7),
                        dict(baF=False, baG=True, baK=False),
                    )
