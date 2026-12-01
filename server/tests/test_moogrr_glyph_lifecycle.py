"""Bomboñigazo from a paid, captured Moogrr through its next turn."""
import os
import struct
import unittest

from tests.jondo_native_support_probe import build_fixture, _drain
from tests.native_recorded_instance_fixture import original_bootstrap_publication


@unittest.skipUnless(
    os.environ.get("WAKFU_NATIVE_TABLE_RUNTIME") == "1", "native catalog runtime"
)
class MoogrrGlyphLifecycleTests(unittest.TestCase):
    def cast(self, case, actor_id, uid, cell, *, critical=False):
        from wakfu_server.combat_los import authoritative_visible
        from wakfu_server.combat_obstacle_condition import footprint
        from wakfu_server.combat_server_spell import prepare_server_spell
        from wakfu_server.combat_spell_commit import commit_spell_transaction

        def visible(origin, destination, fight):
            footprints = {
                actor.id: footprint(actor.position, actor.physical_radius)
                for actor in fight.actors.values()
                if actor.hp > 0
            }
            return authoritative_visible(
                case.map_id, origin, destination, fight, blocking_footprints=footprints
            )

        transaction = prepare_server_spell(
            struct.pack(">qqiih", actor_id, uid, *cell),
            case.characters[7],
            case.monsters,
            case.fight,
            3,
            case.decks[7],
            action_id=case.runtime.action_id + 1,
            critical=critical,
            line_of_sight=visible,
            **case.common,
        )
        commit_spell_transaction(case.runtime, transaction, stats_serializer=case.stats)

    def advance_to(self, case, actor_id):
        for _ in range(len(case.fight.order) + 1):
            if case.fight.current.id == actor_id:
                return
            case.advance()
        self.fail(f"Expected a turn for actor {actor_id}")

    def test_captured_normal_and_critical_glyph_explode_on_casters_next_turn(self):
        from wakfu_server.characters.captured_roster import (
            CapturedCreature,
            OwnedCapturedRoster,
        )
        from wakfu_server.combat_spell_grant_book import grant_record

        capture = OwnedCapturedRoster(
            7,
            (CapturedCreature(0, 4757, "Moogrr"),) + (None,) * 9,
            (True,) + (False,) * 9,
            0,
        )
        owner = dict(
            id=7,
            account_id=3,
            breed=2,
            level=55,
            x=-8,
            y=-7,
            z=-1,
            map_id=1134,
            instance_id=0,
            sex=0,
            appearance=dict(sex=0, clothIndex=0),
            hp=900,
            active_build_index=0,
            builds={},
            inventory_items=[],
            captured_roster=capture.to_record(),
        )
        with original_bootstrap_publication():
            for critical, expected_level in ((False, 55), (True, 68)):
                with self.subTest(critical=critical):
                    case = build_fixture(
                        5113,
                        68,
                        npc_position=(-7, -7, -1),
                        player_position=(-8, -7, -1),
                        allies=((5113, 68, (-3, -7, -1)),),
                        character_source=owner,
                    )
                    _drain(case)
                    self.advance_to(case, 7)
                    self.cast(
                        case, 7, grant_record(case.fight, 7, 7348)["uid"], (-8, -8, -1)
                    )
                    _drain(case)
                    summon = next(
                        a
                        for a in case.fight.actors.values()
                        if getattr(a, "native_summoned_from_symbiot", False)
                    )
                    self.advance_to(case, summon.id)
                    book = summon.native_summon_action_book["actions"]
                    uid = next(
                        action["uid"] for action in book if action["reference"] == 7434
                    )
                    center = (-7, -8, -1)
                    self.cast(case, summon.id, uid, center, critical=critical)
                    (area,) = case.fight.native_effect_areas.values()
                    self.assertEqual(
                        (area["reference"], area["level"], area["cell"]),
                        (1697, expected_level, center),
                    )

                    def marked(identity):
                        ledger = case.fight.actors[identity].state_ledger
                        return any(entry.reference == 7183 for entry in ledger.entries)

                    def health():
                        return {i: actor.hp for i, actor in case.fight.actors.items()}

                    def damage_inflicted():
                        return {
                            i: a.effect_stats[48] for i, a in case.fight.actors.items()
                        }

                    original_damage_inflicted = damage_inflicted()
                    before = health()
                    self.advance_to(case, -7)
                    self.assertTrue(marked(-7))
                    self.assertFalse(marked(-8))
                    self.advance_to(case, 7)
                    self.assertTrue(marked(7))
                    self.assertEqual(before, health())
                    self.assertIn(area["uid"], case.fight.native_effect_areas)
                    self.advance_to(case, summon.id)
                    self.assertNotIn(area["uid"], case.fight.native_effect_areas)
                    after = health()
                    for inside in (-7, 7, summon.id):
                        self.assertLess(after[inside], before[inside])
                        self.assertFalse(marked(inside))
                        self.assertEqual(
                            damage_inflicted()[inside],
                            original_damage_inflicted[inside] - 10,
                        )
                    self.assertEqual(after[-8], before[-8])
                    self.assertFalse(marked(-8))
                    self.assertEqual(
                        damage_inflicted()[-8], original_damage_inflicted[-8]
                    )
                    case.advance()
                    self.advance_to(case, summon.id)
                    self.assertEqual(after, health())
                    self.assertEqual(damage_inflicted(), original_damage_inflicted)
