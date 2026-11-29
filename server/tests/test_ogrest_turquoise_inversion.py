"""Keep Turquoise's entry and exit effects on their native recipients."""

from dataclasses import replace
from types import SimpleNamespace
import unittest


def turquoise_fixture(*, table=4, effects=(237923,), ghosts=()):
    from wakfu_server.combat_ogrest_phase_controller import OGREST_LAYOUT_POLICY, POLICY

    boss = SimpleNamespace(
        id=-4378,
        breed=4378,
        team=0,
        position=(0, -30, 40),
        state_ledger=SimpleNamespace(
            entries=[
                SimpleNamespace(
                    uid=22,
                    reference=4983,
                    caster_id=-4378,
                    target_id=-4378,
                    effect_ids=effects,
                )
            ]
        ),
    )
    players = tuple(
        SimpleNamespace(id=identity, team=1, position=(identity, -24, 40), breed=19)
        for identity in (1, 2)
    )
    fight = SimpleNamespace(
        actors={actor.id: actor for actor in (boss, *players, *ghosts)},
        current=boss,
        phase="active",
        native_timeline_round=table,
        native_encounter_scene_layout={"policy": OGREST_LAYOUT_POLICY, "map_id": 1156},
        native_ogrest_phase_context={
            "policy": POLICY,
            "reference": 4378,
            "boss_id": boss.id,
            "current_phase": 4983,
            "phase_start_table": 4,
        },
        native_active_spell_id=None,
    )
    return boss, fight


class OgrestTurquoiseInversionTests(unittest.TestCase):
    def test_only_turquoise_phase_start_reselects_the_native_challengers(self):
        from wakfu_server.combat_conditions import (
            ConditionActor,
            ConditionContext,
            evaluate_condition,
        )
        from wakfu_server.combat_effect_dispatch import EffectInvocation
        from wakfu_server.combat_effect_resolver import (
            EffectResolutionContext,
            NativeEffectResolver,
        )
        from wakfu_server.combat_event_replay import NativeExternalEvent
        from wakfu_server.combat_ogrest_phase_controller import (
            permits_turquoise_inversion_population,
        )

        boss, fight = turquoise_fixture()
        parent = EffectInvocation(
            237923, 1, boss.id, boss.id, boss.position, state_uid=22
        )
        child = replace(
            parent,
            reference=237924,
            native_explicit_target=True,
            wakemu_fresh_child_selection=True,
        )
        effect = {
            "effect_class": 330,
            "area_class": "anA",
            "criteria": 'IsChallenger("target")',
            "native_target_selector": {"class": "fcE", "mask": (1 << 47) | 8192},
            "parameter_count": 1,
            "parameters": [0.0, 0.0],
            "children": [237936],
        }
        event = NativeExternalEvent(boss.id, (2171,), 3)
        dispatcher = SimpleNamespace(
            _active_activation=(parent, event, None, None),
            _active_ancestors=(237923, 237924),
            native_retention=SimpleNamespace(fight=fight),
        )
        resolver = NativeEffectResolver(
            actors=lambda *_: fight.actors.values(),
            native_context=lambda *_: {
                identity: {
                    "bEe": True,
                    "is_eGj": True,
                    "is_eHH": True,
                    "is_Qq": False,
                }
                for identity in fight.actors
            },
            context=lambda *_: EffectResolutionContext(
                "EFFECTS_ONLY", "immediate", "actors", True
            ),
            direct_target_policies={"237924": (330, False, False)},
            fresh_group_population=lambda definition, invocation: (
                permits_turquoise_inversion_population(
                    dispatcher, definition, invocation
                )
            ),
        )

        def eligible_recipients():
            candidates = resolver.candidate_invocations(effect, child, direct=True)
            return {
                row.target_id
                for row in candidates
                if evaluate_condition(
                    effect["criteria"],
                    ConditionContext(
                        {
                            "target": ConditionActor(
                                actor_id=row.target_id,
                                is_challenger=row.target_id in (1, 2),
                                is_native_ehg=True,
                            )
                        }
                    ),
                )
            }

        self.assertEqual(eligible_recipients(), {1, 2})
        dispatcher._active_activation = (
            parent,
            replace(event, event_ids=(2173,)),
            None,
            None,
        )
        self.assertEqual(eligible_recipients(), set())
        dispatcher._active_activation = (parent, event, None, None)
        fight.native_encounter_scene_layout["map_id"] = 1134
        self.assertEqual(eligible_recipients(), set())
        fight.native_encounter_scene_layout["map_id"] = 1156
        dispatcher._active_ancestors = (237923, 42, 237924)
        self.assertEqual(eligible_recipients(), set())

    def test_turquoise_exit_spell_reselects_only_ghosts_via_original_criterion(self):
        from wakfu_server.combat_active_spell import active_spell_scope
        from wakfu_server.combat_conditions import (
            ConditionActor,
            ConditionContext,
            evaluate_condition,
        )
        from wakfu_server.combat_effect_dispatch import EffectInvocation
        from wakfu_server.combat_effect_resolver import (
            EffectResolutionContext,
            NativeEffectResolver,
        )
        from wakfu_server.combat_ogrest_phase_controller import (
            permits_turquoise_exit_population,
        )

        ghost = SimpleNamespace(id=2513, team=0, position=(0, -25, 40), breed=4528)
        boss, fight = turquoise_fixture(table=7, effects=(235307,), ghosts=(ghost,))
        child = EffectInvocation(
            238608,
            200,
            boss.id,
            boss.id,
            boss.position,
            native_explicit_target=True,
            wakemu_fresh_child_selection=True,
        )
        effect = {
            "effect_class": 330,
            "area_class": "anA",
            "area_native": "empty",
            "criteria": 'IsBreedId("target", 4528)',
            "native_target_selector": {"class": "fcE", "mask": 1 << 47},
            "parameter_count": 1,
            "parameters": [0.0, 0.0],
            "children": [238609],
            "native_effect_flags": [17],
        }
        dispatcher = SimpleNamespace(
            _active_activation=None,
            _active_ancestors=(238606, 238608),
            native_retention=SimpleNamespace(fight=fight),
        )
        resolver = NativeEffectResolver(
            actors=lambda *_: fight.actors.values(),
            native_context=lambda *_: {
                identity: {
                    "bEe": True,
                    "is_eGj": True,
                    "is_eHH": True,
                    "is_Qq": False,
                    "buX": False,
                }
                for identity in fight.actors
            },
            context=lambda *_: EffectResolutionContext(
                "EFFECTS_ONLY", "immediate", "actors", True
            ),
            direct_target_policies={"238608": (330, False, False)},
            fresh_group_population=lambda definition, invocation: (
                permits_turquoise_exit_population(dispatcher, definition, invocation)
            ),
        )

        def eligible_ghosts():
            return {
                row.target_id
                for row in resolver.candidate_invocations(effect, child, direct=True)
                if evaluate_condition(
                    effect["criteria"],
                    ConditionContext(
                        {
                            "target": ConditionActor(
                                actor_id=row.target_id,
                                breed_id=fight.actors[row.target_id].breed,
                                is_native_ehg=True,
                            )
                        }
                    ),
                )
            }

        self.assertEqual(eligible_ghosts(), set())
        with active_spell_scope(fight, 6183, level=200):
            self.assertEqual(eligible_ghosts(), {ghost.id})
            fight.native_timeline_round = 6
            self.assertEqual(eligible_ghosts(), set())
            fight.native_timeline_round = 7
            dispatcher._active_ancestors = (238606, 42, 238608)
            self.assertEqual(eligible_ghosts(), set())
        dispatcher._active_ancestors = (238606, 238608)
        with active_spell_scope(fight, 6184, level=200):
            self.assertEqual(eligible_ghosts(), set())
