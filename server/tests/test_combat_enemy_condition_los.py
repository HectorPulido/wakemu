"""Enemy LOS population, direction, endpoints, and fcr cleanup contracts."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from wakfu_server.combat_enemy_condition_los import (
    enemy_condition_los,
    enemy_condition_los_to,
)
from wakfu_server.combat_conditions import (
    ConditionContext,
    UnknownCondition,
    evaluate_condition,
)


class EnemyConditionLosTests(unittest.TestCase):
    def test_outgoing_condition_defaults_to_unaligned_and_requires_a_boolean(self):
        context = ConditionContext(
            {}, line_of_sight_to_enemy_query=lambda aligned: aligned
        )
        self.assertTrue(evaluate_condition("HasLineOfSightToEnemy(True)", context))
        self.assertFalse(evaluate_condition("HasLineOfSightToEnemy()", context))
        with self.assertRaises(UnknownCondition):
            evaluate_condition("HasLineOfSightToEnemy(1)", context)

    def test_outgoing_condition_never_rays_from_a_retired_or_off_play_caster(self):
        caster = SimpleNamespace(id=1)
        fight = SimpleNamespace(actors={caster.id: caster})
        with patch(
            "wakfu_server.combat_global_pv_collections.global_fighter_registered",
            side_effect=(False, True),
        ), patch(
            "wakfu_server.combat_global_pv_collections.global_fighter_guards",
            return_value={"baF": False},
        ), patch(
            "wakfu_server.combat_casting_los.native_casting_los"
        ) as rays:
            for _ in range(2):
                self.assertFalse(
                    enemy_condition_los_to(
                        fight,
                        None,
                        caster_id=caster.id,
                        target_position=(2, 0, 0),
                        aligned=True,
                    )
                )
        rays.assert_not_called()

    def test_native_population_team_in_play_and_single_endpoint(self):
        selected = SimpleNamespace(id=7, native_los_height=3)
        rows = [
            SimpleNamespace(id=1, team=0),
            SimpleNamespace(id=2, team=1),
            SimpleNamespace(id=3, team=1),
        ]
        fight = SimpleNamespace(
            native_global_pv_collections={}, native_qi_visibility_ignored_slots=[9]
        )
        with patch(
            "wakfu_server.combat_native_actor_lookup.native_actor",
            return_value=selected,
        ), patch(
            "wakfu_server.combat_native_actor_lookup.native_actor_population",
            return_value=rows,
        ), patch(
            "wakfu_server.combat_global_pv_collections.global_fighter_guards",
            side_effect=lambda f, i: {"baF": i != 2},
        ), patch(
            "wakfu_server.combat_casting_los.native_casting_los", return_value=True
        ) as rays:
            self.assertTrue(
                enemy_condition_los(
                    fight,
                    lambda *_: SimpleNamespace(targeting={"is_eGj": True}),
                    affiliation=0,
                    target_id=7,
                    target_position=(8, 9, 4),
                )
            )
        self.assertEqual(rays.call_count, 1)
        self.assertEqual(rays.call_args.args[2:], (3, (8, 9, 4), selected))
        self.assertEqual(fight.native_qi_visibility_ignored_slots, [])

    def test_no_target_returns_false_and_missing_population_fails_closed(self):
        self.assertFalse(
            enemy_condition_los(
                SimpleNamespace(),
                None,
                affiliation=0,
                target_id=7,
                target_position=None,
            )
        )
        with patch(
            "wakfu_server.combat_native_actor_lookup.native_actor",
            return_value=SimpleNamespace(id=7),
        ):
            with self.assertRaisesRegex(ValueError, "population"):
                enemy_condition_los(
                    SimpleNamespace(),
                    None,
                    affiliation=0,
                    target_id=7,
                    target_position=(0, 0, 0),
                )

    def test_fcr_exception_still_clears_native_visibility_exclusions(self):
        selected = SimpleNamespace(id=7)
        fight = SimpleNamespace(
            native_global_pv_collections={}, native_qi_visibility_ignored_slots=[9]
        )
        with patch(
            "wakfu_server.combat_native_actor_lookup.native_actor",
            return_value=selected,
        ), patch(
            "wakfu_server.combat_native_actor_lookup.native_actor_population",
            return_value=[SimpleNamespace(id=3, team=1)],
        ), patch(
            "wakfu_server.combat_global_pv_collections.global_fighter_guards",
            return_value={"baF": True},
        ), patch(
            "wakfu_server.combat_casting_los.native_casting_los",
            side_effect=ValueError("actual ray missing"),
        ):
            with self.assertRaisesRegex(ValueError, "ray missing"):
                enemy_condition_los(
                    fight,
                    lambda *_: SimpleNamespace(targeting={"is_eGj": True}),
                    affiliation=0,
                    target_id=7,
                    target_position=(8, 9, 4),
                )
        self.assertEqual(fight.native_qi_visibility_ignored_slots, [])

    def test_condition_requires_typed_query_and_literal_selector(self):
        seen = []
        context = ConditionContext(
            {}, enemy_line_of_sight_query=lambda selector: seen.append(selector) or True
        )
        self.assertTrue(
            evaluate_condition('HasLineOfSightFromEnemy("caster")', context)
        )
        self.assertEqual(seen, ["caster"])
        for expression, ctx in (
            ("HasLineOfSightFromEnemy()", context),
            ("HasLineOfSightFromEnemy(1)", context),
            ('HasLineOfSightFromEnemy("caster")', ConditionContext({})),
            (
                'HasLineOfSightFromEnemy("caster")',
                ConditionContext({}, enemy_line_of_sight_query=lambda _: 1),
            ),
        ):
            with self.assertRaises(UnknownCondition):
                evaluate_condition(expression, ctx)

    def test_outgoing_aligned_los_uses_caster_and_ordered_enemy_footprint(self):
        caster = SimpleNamespace(
            id=1, team=0, native_fight_affiliation=5, position=(2, 2, 1)
        )
        ally = SimpleNamespace(id=2, team=0, native_fight_affiliation=5)
        off_play = SimpleNamespace(id=3, team=0)
        west = SimpleNamespace(id=4, team=0, position=(0, 2, 4), physical_radius=0)
        wide = SimpleNamespace(id=5, team=0, position=(3, 3, 5), physical_radius=1)
        rows = (caster, ally, off_play, west, wide)
        fight = SimpleNamespace(
            actors={actor.id: actor for actor in rows},
            native_global_pv_collections={},
            native_qi_visibility_ignored_slots=[9],
        )
        authority = lambda *_: SimpleNamespace(targeting={"is_eGj": True})
        with patch(
            "wakfu_server.combat_native_actor_lookup.native_actor_population",
            return_value=rows,
        ), patch(
            "wakfu_server.combat_global_pv_collections.global_fighter_registered",
            return_value=True,
        ), patch(
            "wakfu_server.combat_global_pv_collections.global_fighter_guards",
            side_effect=lambda _, identity: {"baF": identity != off_play.id},
        ), patch(
            "wakfu_server.combat_casting_los.native_casting_los",
            side_effect=lambda _fight, _authority, _source, cell, _target: cell
            == (4, 4, 5),
        ) as rays:
            self.assertTrue(
                enemy_condition_los_to(
                    fight,
                    authority,
                    caster_id=caster.id,
                    target_position=(3, 3, 9),  # Diagonal tie points toward +Y.
                    aligned=True,
                )
            )
        self.assertEqual(
            [call.args[2:] for call in rays.call_args_list],
            [
                (caster.id, cell, wide)
                for cell in ((2, 3, 5), (2, 4, 5), (3, 3, 5), (3, 4, 5), (4, 4, 5))
            ],
        )
        self.assertEqual(fight.native_qi_visibility_ignored_slots, [])

    def test_outgoing_unaligned_or_coincident_target_allows_any_direction(self):
        caster = SimpleNamespace(id=1, team=0, position=(2, 2, 1))
        west = SimpleNamespace(id=2, team=1, position=(0, 2, 4), physical_radius=0)
        fight = SimpleNamespace(
            actors={caster.id: caster, west.id: west},
            native_global_pv_collections={},
            native_qi_visibility_ignored_slots=[],
        )
        authority = lambda *_: SimpleNamespace(targeting={"is_eGj": True})
        with patch(
            "wakfu_server.combat_native_actor_lookup.native_actor_population",
            return_value=[west],
        ), patch(
            "wakfu_server.combat_global_pv_collections.global_fighter_registered",
            return_value=True,
        ), patch(
            "wakfu_server.combat_global_pv_collections.global_fighter_guards",
            return_value={"baF": True},
        ), patch(
            "wakfu_server.combat_casting_los.native_casting_los", return_value=True
        ) as rays:
            for aligned, point, visible in (
                (True, (3, 2, 1), False),
                (False, (3, 2, 1), True),
                (True, (2, 2, 9), True),
                (False, None, False),
            ):
                with self.subTest(aligned=aligned, point=point):
                    self.assertEqual(
                        enemy_condition_los_to(
                            fight,
                            authority,
                            caster_id=caster.id,
                            target_position=point,
                            aligned=aligned,
                        ),
                        visible,
                    )
        self.assertEqual(rays.call_count, 2)
        self.assertEqual(rays.call_args.args[2:], (caster.id, west.position, west))
