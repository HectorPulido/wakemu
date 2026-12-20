"""Actual owned area storage remains eligible for native read-only cell batches."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from test_combat_condition_cell_batch import CellBatchOwnedTests
from wakfu_server import combat_condition_cell_batch as batch
from wakfu_server.combat_area_membership import OwnedAreaRow
from wakfu_server.combat_retained_collections import OwnedMap
from wakfu_server.combat_state_ledger import StateLedger
from wakfu_server.combat_condition_selection_scope import (
    condition_actor_selection_scope,
)


class NativeAreaCellBatchTests(unittest.TestCase):
    def test_multiple_area_filter_shares_only_validated_rows_until_shuffle(self):
        from wakfu_server import combat_effect_area_queries as areas
        from wakfu_server.combat_condition_selection_scope import (
            current_condition_actor_cache as current_cache,
        )
        from wakfu_server.combat_multiple_target_group import select_multiple_targets
        from wakfu_server.combat_native_criterion_failure import (
            evaluate_native_effect_condition as evaluate,
        )

        f = CellBatchOwnedTests()
        f.setUp()
        f.dispatcher.native_condition_cell_batch_factory = f.factory
        f.effect["criteria"] = (
            '(IsSpecificArea(1650) and not HasState(6998, "caster")) or '
            '(IsSpecificArea(1235) and not HasState(7011, "caster") '
            "and not CellContainsSpecificEffectArea(1235))"
        )
        candidates = []
        for uid in (901, 902, 903):
            f.fight.native_effect_areas[uid] = OwnedAreaRow(
                dict(
                    uid=uid,
                    reference=1235,
                    owner_id=7,
                    cell=(0, 1, 0),
                    direction=0,
                    native_running_effect_manager=False,
                    native_area_contract="faY",
                    native_cells_xy=((0, 1),),
                    native_qq_bhi=False,
                    native_qq_guard_source="Qq.constructor",
                )
            )
            candidates.append(
                replace(f.original, target_id=uid, native_target_cell_argument=False)
            )

        def scope(items):
            return batch.multiple_target_scope(
                f.dispatcher, f.effect, None, evaluate, items
            )

        def condition(item):
            self.assertIsNone(current_cache(f.adapter, f.fight))
            return evaluate(f.effect["criteria"], f.dispatcher.condition_context(item))

        def draw():
            self.assertIsNone(current_cache(areas._AREA_SELECTION_CACHE_OWNER, f.fight))
            return 0.25

        def select(filter_scope):
            return select_multiple_targets(
                {"parameters": [3, 1, 1]},
                candidates,
                caster_position=(0, 0, 0),
                position=None,
                condition=condition,
                rng=draw,
                condition_scope=filter_scope,
            )

        with patch.object(areas, "_fresh_rows", wraps=areas._fresh_rows) as reads:
            ordinary = select(None)
            self.assertEqual(len(ordinary), 3)
            # Two context reads, two identities and one cell query per candidate.
            self.assertEqual(reads.call_count, 15)
            reads.reset_mock()
            self.assertEqual(select(scope), ordinary)
            self.assertEqual(reads.call_count, 1)
            with self.assertRaisesRegex(ValueError, "Unaudited native effect-area"):
                with scope(candidates):
                    self.assertTrue(condition(candidates[0]))
                    with condition_actor_selection_scope(enabled=False):
                        f.fight.native_effect_areas[903]["uid"] = 999
                    condition(candidates[1])
            self.assertIsNone(current_cache(areas._AREA_SELECTION_CACHE_OWNER, f.fight))
            f.fight.native_effect_areas[903]["uid"] = 903
            self.assertEqual(select(scope), ordinary)
            self.assertEqual(reads.call_count, 4)
        for activation, evaluator in ((object(), evaluate), (None, lambda *_: True)):
            self.assertFalse(
                batch._pure_target_filter(
                    f.dispatcher, f.effect, activation, evaluator, candidates
                )
            )
        with patch.object(
            f.dispatcher, "condition_context", wraps=f.dispatcher.condition_context
        ):
            self.assertFalse(
                batch._pure_target_filter(
                    f.dispatcher, f.effect, None, evaluate, candidates
                )
            )
        f.fight.native_effect_areas[903]["native_area_contract"] = "faN"
        self.assertFalse(
            batch._pure_target_filter(
                f.dispatcher, f.effect, None, evaluate, candidates
            )
        )
        f.fight.native_effect_areas[903]["native_area_contract"] = "faY"
        f.effect["criteria"] += " or GetRandomNumber(3) == 1"
        self.assertFalse(
            batch._pure_target_filter(
                f.dispatcher, f.effect, None, evaluate, candidates
            )
        )

    def test_state_range_area_rows_expire_on_nested_mutation_and_batch_exit(self):
        from wakfu_server import combat_range_conditions as ranges
        from wakfu_server.combat_native_criterion_failure import (
            evaluate_native_effect_condition,
        )

        fixture = CellBatchOwnedTests()
        fixture.setUp()
        criteria = 'GetStateCountInRange(1, "target", 7001) < 1'
        fixture.effect["criteria"] = criteria
        frame = fixture.frame()
        self.assertIsNotNone(frame)
        cells = ((1, 1, 0), (2, 2, 0))
        invocations = [replace(fixture.original, cell=cell) for cell in cells]
        ordinary = [
            evaluate_native_effect_condition(
                criteria, fixture.dispatcher.condition_context(invocation)
            )
            for invocation in invocations
        ]
        with patch.object(
            ranges, "area_state_count", wraps=ranges.area_state_count
        ) as count, condition_actor_selection_scope(), frame:
            actual = []
            for invocation in invocations:
                actual.append(
                    frame.evaluate(
                        criteria,
                        frame.condition(invocation),
                        evaluate_native_effect_condition,
                    )
                )
                if len(actual) == 1:
                    first = frame.state_area_rows
                    self.assertIsNotNone(first)
            self.assertEqual(actual, ordinary)
            self.assertIs(frame.state_area_rows, first)
            self.assertEqual(
                [call.kwargs["center"] for call in count.call_args_list], list(cells)
            )
            with patch.object(
                ranges,
                "attest_state_area_population",
                wraps=ranges.attest_state_area_population,
            ) as custom:
                frame.condition(fixture.original).state_range_query(
                    1, "target", 7001, -1, True, ""
                )
                self.assertEqual(custom.call_count, 1)
                self.assertIsNone(frame.state_area_rows)
            frame.condition(fixture.original).state_range_query(
                1, "target", 7001, -1, True, ""
            )
            self.assertIsNotNone(frame.state_area_rows)
            with condition_actor_selection_scope(enabled=False):
                fixture.fight.native_effect_areas[901] = OwnedAreaRow(
                    dict(
                        uid=901,
                        reference=1546,
                        cell=(99, 99, 0),
                        owner_id=7,
                        direction=0,
                        native_hour_contract=True,
                        native_state_carriers=[1],
                    )
                )
            with self.assertRaisesRegex(ValueError, "state-manager population"):
                frame.condition(fixture.original).state_range_query(
                    1, "target", 7001, -1, True, ""
                )
        self.assertIsNone(frame.state_area_rows)

    @patch(
        "wakfu_server.combat_effect_area.native_effect_areas",
        return_value={"378": {"type": "GLYPH", "raw_bcR": False}},
    )
    def test_specific_area_checks_reuse_only_the_current_filter_registry(self, _areas):
        from wakfu_server import combat_qi_fight
        from wakfu_server.combat_native_criterion_failure import (
            evaluate_native_effect_condition,
        )

        fixture = CellBatchOwnedTests()
        fixture.setUp()
        areas = fixture.fight.native_effect_areas
        cells = ((0, 0, 0), (1, 0, 0), (2, 2, 0))
        for uid, owner, cell in ((901, 7, cells[0]), (902, -7, cells[1])):
            areas[uid] = OwnedAreaRow(
                dict(
                    uid=uid,
                    reference=378,
                    owner_id=owner,
                    cell=cell,
                    direction=0,
                    native_area_contract="faY",
                    native_cells_xy=(cell[:2],),
                    native_qq_bhi=False,
                    native_qq_guard_source="Qq.constructor",
                )
            )
        for criteria, expected in (
            ("CellContainsSpecificEffectArea(378)", [True, True, False]),
            ("CellContainsSpecificEffectArea(378, True)", [True, False, False]),
        ):
            fixture.effect["criteria"] = criteria
            frame = fixture.frame()
            invocations = [replace(fixture.original, cell=cell) for cell in cells]
            ordinary = [
                evaluate_native_effect_condition(
                    criteria, fixture.dispatcher.condition_context(invocation)
                )
                for invocation in invocations
            ]
            self.assertEqual(ordinary, expected)
            with patch.object(
                combat_qi_fight,
                "current_registry",
                wraps=combat_qi_fight.current_registry,
            ) as reads, condition_actor_selection_scope(), frame:
                actual = [
                    frame.evaluate(
                        criteria,
                        frame.condition(invocation),
                        evaluate_native_effect_condition,
                    )
                    for invocation in invocations
                ]
                self.assertEqual(reads.call_count, 1)
            self.assertIsNone(frame.registry)
            self.assertEqual(actual, ordinary)

    def test_owned_area_binding_shared_reads_mutation_and_custom_fallback(self):
        fixture = CellBatchOwnedTests()
        fixture.setUp()
        fight = fixture.fight
        self.assertIs(type(fight.native_effect_areas), OwnedMap)
        # Empty native Fight (the previous unconditional fallback).
        self.assertIsNotNone(fixture.frame())
        # Reuse the maintained native hour-area snapshot contract and point
        # geometry, away from queried cells (no synthetic Qq target authority).
        from test_combat_ready_area_conditions import ReadyAreaConditionTests

        area_fixture = ReadyAreaConditionTests()
        area_fixture.setUp()
        row = OwnedAreaRow(area_fixture.fight.native_effect_areas[901])
        row.update(
            uid=9001,
            cell=(99, 99, 0),
            native_running_effect_manager=True,
            state_ledger=StateLedger(9001),
        )
        fight.native_effect_areas[9001] = row
        self.assertIs(fight.native_effect_areas[9001], row)
        frame = fixture.frame()
        values, shared = [], []
        cells = ((0, 0, 0), (2, 2, 0), (3, 3, 0))
        baseline = [
            fixture.dispatcher.condition_context(
                replace(fixture.original, cell=cell)
            ).enemy_range_query(0, 99, "target", False, False)
            for cell in cells
        ]
        with frame, condition_actor_selection_scope():
            for cell in cells:
                context = frame.condition(replace(fixture.original, cell=cell))
                values.append(context.enemy_range_query(0, 99, "target", False, False))
                shared.append(frame.range_population)
            self.assertTrue(all(value is shared[0] for value in shared))
            self.assertIsNotNone(shared[0])
            with condition_actor_selection_scope(enabled=False):
                fight.actors[-7].native_fight_properties = frozenset({42})
            fresh = frame.condition(fixture.original)
            self.assertEqual(fresh.enemy_range_query(0, 99, "caster", False, False), 0)
            self.assertIsNot(frame.range_population, shared[0])
        self.assertEqual(values, baseline)
        self.assertIsNone(frame.range_population)
        # Exact owned outer storage is insufficient with an opaque value/read.
        row["opaque"] = object()
        self.assertFalse(batch._native_area_population_inert(fight))
        del row["opaque"]
        # Exact native rows are slotted; per-instance getters cannot be set.
        with self.assertRaises(AttributeError):
            row.get = lambda *args: None

        class CustomRow(OwnedAreaRow):
            def get(self, *args):
                raise AssertionError("opaque row reader must not execute")

        # Raw insertion avoids invoking membership setters on this intentionally
        # malformed custom row; admission must reject it before any reads.
        dict.__setitem__(fight.native_effect_areas, 9001, CustomRow(row))
        try:
            self.assertFalse(batch._native_area_population_inert(fight))
        finally:
            dict.__setitem__(fight.native_effect_areas, 9001, row)
        with patch.object(
            fight.native_effect_areas,
            "values",
            side_effect=AssertionError("opaque reader"),
        ):
            self.assertFalse(batch._native_area_population_inert(fight))

        class CustomMap(dict):
            def items(self):
                raise AssertionError("custom map must not be read")

        owned = fight.native_effect_areas
        try:
            fight.native_effect_areas = CustomMap()
            self.assertFalse(batch._native_area_population_inert(fight))
            other = CellBatchOwnedTests()
            other.setUp()
            fight.native_effect_areas = other.fight.native_effect_areas
            self.assertFalse(batch._native_area_population_inert(fight))
        finally:
            fight.native_effect_areas = owned
        self.assertTrue(batch._native_area_population_inert(fight))
