"""Authoritative recipient coverage and conservative support eligibility."""
from types import SimpleNamespace as N
import unittest
from unittest.mock import patch

from wakfu_server.combat_conditions import ConditionActor, ConditionContext
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_capabilities import (
    empty_aim_cells,
    project_support,
    rejected_self_cast,
    rejected_support_cells,
)
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot import mechanic_areas


class SupportCriteriaTests(unittest.TestCase):
    def test_bounded_empty_aims_match_full_ranking_and_keep_ally_exit_free(self):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_geometry import (
            GeometryProjectionCache,
        )

        cells = [(x, y, 0) for x in range(8) for y in range(5)]
        edges = [(cells[1], cells[i]) for i in (0, 2, 2, 6)]
        geometry = GeometryProjectionCache().get(cells, edges, catalog_revision="test")
        caster = N(id=1, position=cells[0])
        allies = [
            dict(id=1, team=0, cell=0, hp=10),
            dict(id=2, team=0, cell=1, hp=20, extraCells=[6]),
        ]

        def distance(i, j):
            return sum(abs(a - b) for a, b in zip(cells[i], cells[j]))

        for enemies in ([], [39], [7, 24, 37], list(range(10, 40))):
            actors = allies + [dict(id=10 + i, team=1, cell=i, hp=1) for i in enemies]
            free = set(range(len(cells))) - {0, 1, 6, *enemies}
            near = sorted(free, key=lambda i: (i == 2, distance(i, 0), i))
            forward = sorted(
                free,
                key=lambda i: (
                    i == 2,
                    min((distance(i, j) for j in enemies), default=0),
                    distance(i, 0),
                    i,
                ),
            )
            expected = list(dict.fromkeys(near[:6] + forward + near))[:12]
            with self.subTest(enemies=len(enemies)):
                self.assertEqual(
                    empty_aim_cells(
                        N(edges=edges),
                        caster,
                        geometry.indices,
                        actors,
                    ),
                    expected,
                )
                self.assertEqual(
                    empty_aim_cells(
                        N(edges=None),
                        caster,
                        geometry.indices,
                        actors,
                        geometry=geometry,
                    ),
                    expected,
                )

    def test_zero_range_cast_uses_current_qi_target_and_all_root_selectors(self):
        from wakfu_server.combat_casting_context import NativeOwnedCastingContext

        actor = N(id=-7, position=(4, 1, 2))
        fight = N(actors={actor.id: actor}, native_qi_snapshot={})
        entry = dict(id=2784, grade=1)
        rule = dict(maximum=0, roots=[64421, 183285])
        args = None, fight, actor, entry, rule

        def target(context):
            context.target = actor

        with patch.object(
            NativeOwnedCastingContext,
            "resolve_target_fighter",
            autospec=True,
            side_effect=target,
        ) as resolve:
            cache = {}
            expected = dict(
                type="cast", spellId=2784, level=1, target=[4, 1, 2], targetId=-7
            )
            self.assertEqual(rejected_self_cast(*args, cache), expected)
            self.assertEqual(rejected_self_cast(*args, cache), expected)
            resolve.assert_called_once()
            resolve.side_effect = lambda context: None
            self.assertIsNone(rejected_self_cast(*args, {}))
            rule["roots"].append(318646)  # This root permits the caster.
            self.assertIsNone(rejected_self_cast(*args, cache))
            rule["roots"].pop()
            fight.native_encounter_scene = dict(
                descriptor=dict(reviewed_cellless_casts=[{}])
            )
            self.assertIsNone(rejected_self_cast(*args, cache))
            fight.native_encounter_scene = None
            rule["maximum"] = 1
            self.assertIsNone(rejected_self_cast(*args, cache))

    def test_prisoner_uses_each_visible_player_radius(self):
        row = dict(
            reference=1173,
            uid=11,
            owner_id=-1,
            cell=(0, 0, 0),
            native_cells_xy=((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1)),
        )
        cells = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 2, 0), (-1, 0, 0)]
        visible = [
            N(
                id=i + 1,
                controlled=True,
                hp=100,
                position=cell,
                physical_radius=int(i == 3),
            )
            for i, cell in enumerate(cells)
        ]
        fight = N(native_effect_areas={11: row})
        with patch(
            "wakfu_server.combat_area_authority.area_guards",
            return_value=dict(baG=False, baK=False, baF=True),
        ):
            args = fight, N(physical_radius=1), dict(zip(cells, range(5)))
            (area,) = mechanic_areas(*args, visible=visible, hidden={5})
            self.assertEqual(area["coveredPlayerIds"], [1, 2, 4])
            self.assertEqual(area["cells"], [0, 1, 4])
            row["reference"] = 655
            (other,) = mechanic_areas(*args, visible=visible)
            self.assertNotIn("coveredPlayerIds", other)
            self.assertIn(2, other["cells"])

    def test_support_rejects_only_proven_failed_current_cells(self):
        actor = N(id=1, position=(0, 0, 0))
        fight = N(native_effect_areas={})
        support = dict(effects=[{}], candidateCells=[0, 1, 2])
        entry = dict(id=7258, grade=1, nativeSupport=support)
        rule = dict(
            cast_criterion_native_present=True,
            cast_criterion_raw=(
                'not IsChallenger("target") and not IsBreedId("target", 5329) '
                'and not IsBreedId("target", 5342) and ((IsSummon("target") and IsEnemy()) '
                'or (IsSummon("target") and IsBreedId("target", 5304)) '
                "or CellContainsEffectAreaType(0) or CellContainsEffectAreaType(2) "
                "or CellContainsEffectAreaType(19))"
            ),
            minimum=1,
            maximum=1,
        )
        cells = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (2, 0, 0)]
        actors = [dict(hp=20, cell=i) for i in (3, 4)]

        def cell_context(adapter, fight, plan, source, cell):
            if cell == cells[2]:
                raise ValueError("unknown")
            if cell == cells[3]:
                return ConditionContext(
                    actors={"target": ConditionActor(is_challenger=True)}
                )
            return ConditionContext(
                actors={},
                null_actor_aliases=frozenset({"target"}),
                effect_target_absent=True,
                enemy_target_kind="cell",
                cell_area_type_query=lambda kind, owned: cell == cells[1] and kind == 2,
            )

        args = None, fight, actor, entry, rule, actors, cells
        with patch(
            "wakfu_server.combat_casting_context.cast_cell_condition",
            side_effect=cell_context,
        ) as query, patch(
            "wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline.clock_now",
            return_value=0,
        ):
            self.assertEqual(rejected_support_cells(*args, {}), [0, 3])
            self.assertEqual(query.call_count, 4)
            self.assertFalse(rejected_support_cells(*args, {"criterion_seconds": 0}))
            fight.native_effect_areas[1] = dict(native_hidden=True)
            self.assertFalse(rejected_support_cells(*args, {}))
            fight.native_effect_areas.clear()
            rule["cast_criterion_raw"] = "IsTargetCellFree()"
            self.assertFalse(rejected_support_cells(*args, {}))
            self.assertEqual(query.call_count, 4)

    def test_positive_caster_only_rule_reuses_current_cost_context(self):
        actor = N(id=-7, position=(0, 0, 0))
        entry = dict(
            id=3049, grade=113, nativeSupport=dict(effects=[{}], candidateCells=[0, 1])
        )
        rule = dict(cast_criterion_native_present=True, minimum=1, maximum=3)
        args = (
            None,
            N(native_effect_areas={}),
            actor,
            entry,
            rule,
            [],
            [(1, 0, 0), (0, 1, 0)],
        )
        context = ConditionContext(
            actors={
                "caster": ConditionActor(
                    is_summon=False,
                    state_ids=frozenset(),
                )
            }
        )
        with patch(
            "wakfu_server.combat_casting_context.cast_cell_condition",
            return_value=context,
        ) as query, patch(
            "wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline.clock_now",
            return_value=0,
        ):
            for raw in ('not IsSummon("caster")', 'not HasState(7134, "caster")'):
                rule["cast_criterion_raw"] = raw
                self.assertEqual(
                    rejected_support_cells(*args, {}, caster_context=context), []
                )
            query.assert_not_called()
            self.assertEqual(rejected_support_cells(*args, {}), [])
            self.assertEqual(query.call_count, 1)
            rule["cast_criterion_raw"] = 'IsSummon("caster")'
            self.assertEqual(
                rejected_support_cells(*args, {}, caster_context=context), [0, 1]
            )
            self.assertEqual(query.call_count, 3)

    def test_summon_criterion_checks_border_and_caster_state_without_other_selectors(
        self,
    ):
        cells = [(-30, 106, 0), (-29, 105, 0), (-29, 107, 0), (-28, 106, 0)]
        actor = N(id=-7, position=(-29, 106, 0))
        fight = N(native_effect_areas={})
        entry = dict(
            id=6507,
            grade=93,
            nativeSupport=dict(
                effects=[],
                summons=[{}],
                candidateCells=list(range(len(cells))),
            ),
        )
        raw = 'not CellContainsEffectAreaType(5)\r\nand not HasState(7134, "caster")'
        rule = dict(
            cast_criterion_native_present=True,
            cast_criterion_raw=raw,
            minimum=1,
            maximum=5,
        )
        states = frozenset()

        def context(adapter, preview, plan, identity, cell):
            return ConditionContext(
                actors={"caster": ConditionActor(state_ids=states)},
                cell_area_type_query=lambda kind, owned: kind == 5
                and cell in cells[::2],
            )

        args = None, fight, actor, entry, rule, [], cells
        with patch(
            "wakfu_server.combat_casting_context.cast_cell_condition",
            side_effect=context,
        ) as query, patch(
            "wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline.clock_now",
            return_value=0,
        ):
            self.assertEqual(rejected_support_cells(*args, {}), [0, 2])
            states = frozenset({7134})
            self.assertEqual(rejected_support_cells(*args, {}), [0, 1, 2, 3])
            states = None
            self.assertEqual(rejected_support_cells(*args, {}), [0, 2])
            query.reset_mock()
            rule["cast_criterion_raw"] = raw.replace("caster", "target")
            self.assertEqual(rejected_support_cells(*args, {}), [])
            query.assert_not_called()

    def test_unsupported_healing_shape_never_emits_partial_envelope(self):
        heal = dict(
            effect_class=25,
            variant=0,
            parameters=[20, 0],
            parameter_count=1,
            probability_base=100,
            probability_per_level=0,
            minimum_level=0,
            maximum_level=200,
            children=[],
            criteria="",
            native_effect_flags=[],
            application_flag="NONE",
            target_masks=[[] for _ in range(7)],
            native_target_selector=dict(mask=5, **{"class": "fcE"}),
            area_class="unknown",
            area_native="unknown",
        )
        compiled = N(effects={"1": heal})
        with patch(
            "wakfu_server.combat_static_catalogs.characteristic_registry",
            return_value={"effects": {}},
        ), patch(
            "wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_area.area_projection",
            side_effect=ValueError("unsupported shape"),
        ):
            support = project_support(compiled, [1], 10, actor=None, fight=None)
        self.assertEqual(support["effects"], [])
        self.assertIn("unknown_healing_area:1", support["unknown"])
