"""Native end-of-turn Riktus Trap and unchanged ordinary eYC selection."""

import unittest
from dataclasses import replace

from tests.jondo_native_support_probe import build_fixture, _drain
from tests.native_recorded_instance_fixture import original_bootstrap_publication
from wakfu_server.combat_effect_dispatch import EffectInvocation
from wakfu_server.combat_multiple_target_group import (
    multiple_target_spec,
    selection_values,
)


class RiktusTrapTests(unittest.TestCase):
    def test_ordinary_groups_and_future_authored_parameters_are_unchanged(self):
        inv = EffectInvocation(270411, 157, -7, None, (-110, -62, 40))
        effect = dict(
            effect_class=345,
            area_native="circle-10",
            criteria='IsChallenger("target")',
            native_target_selector=dict(mask=1125899906842633),
            children=[270412],
            parameters=[1.0, 0.0],
        )
        values = dict(parameters=[1], probability=100.0)
        for current, row, ancestors in (
            (replace(inv, reference=269486), effect, (282120,)),
            (inv, effect, ()),
            (inv, dict(effect, parameters=[1, 0, 0, 0]), (282120,)),
            (inv, dict(effect, criteria=""), (282120,)),
        ):
            self.assertIs(selection_values(row, current, ancestors, values), values)
        self.assertFalse(multiple_target_spec(values)[1])

    def test_ordinary_end_turn_creates_mines_and_stepping_on_one_consumes_it(self):
        with original_bootstrap_publication():
            case = build_fixture(
                4534,
                157,
                map_id=1207,
                npc_position=(-110, -62, 40),
                player_position=(-113, -62, 40),
            )
            _drain(case)
            if case.fight.current.id != -7:
                case.advance()
            self.assertEqual(case.fight.current.id, -7)

            def mines():
                return {
                    uid: tuple(row["cell"])
                    for uid, row in case.fight.native_effect_areas.items()
                    if row["reference"] == 1372 and row["owner_id"] == -7
                }

            self.assertFalse(mines())
            case.advance()
            self.assertEqual(case.fight.current.id, 7)
            active = mines()
            self.assertEqual(len(set(active.values())), 3)
            route = case.path_to(7, lambda pos: pos in active.values())
            self.assertTrue(route)
            triggered = next(uid for uid, cell in active.items() if cell == route[-1])
            before = case.fight.actors[7].hp
            self.assertTrue(case.player_move_prefix(7, route))
            _drain(case)
            after = case.fight.actors[7]
            self.assertEqual(after.position, route[-1])
            self.assertLess(after.hp, before)
            self.assertEqual(set(mines()), set(active) - {triggered})
            self.assertTrue(
                any(
                    event.get("source_id") == triggered
                    and event.get("target_id") == 7
                    and event.get("kind") == "damage"
                    for event in case.fight.events
                )
            )
