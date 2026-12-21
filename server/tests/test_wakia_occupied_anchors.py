"""Bounded rejection of current occupied aims for self-only root selectors."""
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch

from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_capabilities import (
    rejected_occupied_anchors,
)


class OccupiedAnchorTests(unittest.TestCase):
    def setUp(self):
        self.actor = N(id=-7, position=(0, 0, 0))
        self.fight = N(native_qi_snapshot={}, actors={self.actor.id: self.actor})
        self.entry = dict(id=3049, nativeSupport=dict(castAnchorRequired=True))
        self.rule = dict(minimum=1, maximum=3, roots=[71804, 72649, 71805])
        self.cells = ((0, 0, 0), (1, 0, 0), (0, 2, 0), (0, 3, 0), (0, 4, 0))
        self.rows = [
            dict(id=i, hp=10, cell=n) for n, i in enumerate((-7, 79, 80, 81, 82))
        ]
        self.roots = {
            str(root): dict(
                native_selector_present=True,
                native_target_selector={"class": "fcE", "mask": 2},
            )
            for root in self.rule["roots"]
        }
        self.cache = {}
        self.queries = []

        def resolve(cast):
            self.queries.append(cast.cell)
            # A confirmed other actor, a stacked caster, then a null fighter.
            cast.target = {self.cells[1]: N(id=79), self.cells[2]: self.actor}.get(
                cast.cell
            )

        self.enterContext(
            patch(
                "wakfu_server.combat_casting_context.casting_root_catalog",
                return_value=dict(roots=self.roots),
            )
        )
        self.enterContext(
            patch(
                "wakfu_server.combat_casting_context.NativeOwnedCastingContext.resolve_target_fighter",
                autospec=True,
                side_effect=resolve,
            )
        )
        self.enterContext(
            patch(
                "wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline.clock_now",
                return_value=0.0,
            )
        )

    def rejected(self):
        return rejected_occupied_anchors(
            None,
            self.fight,
            self.actor,
            self.entry,
            self.rule,
            self.rows,
            self.cells,
            self.cache,
        )

    def test_only_proven_other_fighter_rejected_and_queries_reused(self):
        self.assertEqual(self.rejected(), [1])
        self.assertEqual(self.rejected(), [1])
        self.assertEqual(self.queries, list(self.cells[1:4]))
        self.rows[1]["hp"] = 0
        self.assertEqual(self.rejected(), [])

    def test_apparent_empty_aim_needs_matching_qi_even_on_an_off_play_body(self):
        self.entry["nativeSupport"]["candidateCells"] = [1, 2, 3]
        self.rows = [self.rows[0], dict(id=79, hp=0, cell=4, extraCells=[1, 2, 3])]
        self.assertEqual(self.rejected(), [1])  # Caster and absent QI are not vetoes.
        self.rows[1]["id"] = 80
        self.assertEqual(self.rejected(), [])
        self.assertEqual(self.queries, list(self.cells[1:4]))

    def test_mixed_null_unknown_and_cellless_selectors_have_no_veto(self):
        last = self.roots["71805"]
        for mask in (4, 8, -1):
            last["native_target_selector"]["mask"] = mask
            self.assertEqual(self.rejected(), [])
        last["native_target_selector"]["mask"] = 2
        last["native_selector_present"] = False
        self.assertEqual(self.rejected(), [])
        last["native_selector_present"] = True
        self.fight.native_encounter_scene = dict(
            descriptor=dict(reviewed_cellless_casts=[{}])
        )
        self.assertEqual(self.rejected(), [])
        self.fight.native_encounter_scene = None
        self.cache["criterion_seconds"] = 0
        self.assertEqual(self.rejected(), [])
        self.assertEqual(self.queries, [])
