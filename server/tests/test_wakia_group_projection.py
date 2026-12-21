"""Class330 forecasts must respect native call limits before scoring leaves."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server.combat_effect_groups import decode_group_mode, execute_ordered_group
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_capabilities import project_support
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot import (
    projected_no_self_heal,
    semantic_rows,
)


def effect(family, parameters, *, mask=9, children=()):
    return dict(
        effect_class=family,
        variant=0,
        minimum_level=0,
        maximum_level=200,
        parameters=parameters,
        parameter_count=len(parameters) // 2,
        probability_base=100,
        probability_per_level=0,
        native_target_selector={"class": "fcE", "mask": mask},
        area_class="anD",
        area_native="point",
        children=children,
        application_flag="NONE",
        native_effect_flags=[],
        target_masks=[[] for _ in range(7)],
        criteria="",
    )


def book(parameters):
    return SimpleNamespace(
        effects={
            "1": effect(330, parameters, mask=1, children=[2, 3, 4]),
            "2": effect(2, [10, 0]),
            "3": effect(2, [50, 0]),
            "4": effect(25, [20, 0], mask=5),
        }
    )


class OrderedGroupProjectionTests(unittest.TestCase):
    def setUp(self):
        registry = patch(
            "wakfu_server.combat_static_catalogs.characteristic_registry",
            return_value={"effects": {}},
        )
        registry.start()
        self.addCleanup(registry.stop)

    def test_attempt_limit_and_level_growth_match_native_order(self):
        for limit, growth, expected in (
            (1, 0, [2]),
            (0, 0.2, [2, 3]),
            (0, 0, [2, 3, 4]),
        ):
            with self.subTest(limit=limit, growth=growth):
                compiled = book([limit, growth])
                calls = execute_ordered_group(
                    decode_group_mode([limit + int(10 * growth)]),
                    compiled.effects["1"]["children"],
                    caster_id=1,
                    target_id=2,
                    target_cell=(1, 0, 0),
                    execute_child=lambda child: False,
                )
                self.assertEqual([call.child_id for call in calls], expected)
                rows, unknown = semantic_rows(compiled, [1], 10)
                self.assertEqual(
                    list(dict.fromkeys(r["nativeReference"] for r in rows)), expected
                )
                self.assertFalse(projected_no_self_heal(rows, unknown))
                support = project_support(compiled, [1], 10, fight=None, actor=None)
                self.assertEqual("heal" in support["intents"], 4 in expected)

    def test_rejected_first_attempt_and_duplicate_each_consume_a_slot(self):
        compiled = book([1, 0])
        compiled.effects["2"]["minimum_level"] = 30
        self.assertEqual(semantic_rows(compiled, [1], 10)[0], [])
        compiled.effects["1"].update(parameters=[2, 0], children=[3, 3, 4])
        rows, _ = semantic_rows(compiled, [1], 10)
        self.assertEqual({r["nativeReference"] for r in rows}, {3})

    def test_success_limit_omits_uncertain_suffix_but_keeps_opposed_options(self):
        compiled = book([1, 0, 1, 0])
        rows, unknown = semantic_rows(compiled, [1], 10)
        self.assertEqual([r["nativeReference"] for r in rows], [2])
        self.assertIn("group_success_dependent_suffix:1", unknown)
        support = project_support(compiled, [1], 10, fight=None, actor=None)
        self.assertIn("group_success_dependent_suffix:1", support["unknown"])
        self.assertNotIn("heal", support["intents"])
        compiled.effects["1"]["children"] = [4, 2]
        rows, unknown = semantic_rows(compiled, [1], 10)
        self.assertNotIn("group_success_dependent_suffix:1", unknown)
        self.assertEqual(
            [(r["kind"], r["target"]) for r in rows],
            [("heal", "ally"), ("heal", "self"), ("damage", "enemy")],
        )

    def test_unknown_draw_or_cell_population_preserves_independent_attack(self):
        for parameters, area, reason in (
            ([1, 0, 0, 0, 1, 0, 1, 0], "anD", "relative_group_selection"),
            ([1, 0, 0, 0, 0, 0], "anH", "limited_group_cell_population"),
            ([1, 0, 0, 0, 2, 0], "anD", "unknown_group_route"),
        ):
            with self.subTest(reason=reason):
                compiled = book(parameters)
                compiled.effects["1"]["area_class"] = area
                compiled.effects["5"] = effect(2, [7, 0])
                rows, unknown = semantic_rows(compiled, [1, 5], 10)
                self.assertEqual([r["nativeReference"] for r in rows], [5])
                self.assertIn(reason + ":1", unknown)


if __name__ == "__main__":
    unittest.main()
