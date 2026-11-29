"""The native shell glyph selects Minibulia during the player's entry."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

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
from wakfu_server.combat_sanctuary_exposure import permits_sanctuary_shell_population


class SanctuaryShellExposureTests(unittest.TestCase):
    def setUp(self):
        self.entry = SimpleNamespace(
            id=369, team=1, hp=12000, controlled=True, position=(1, 2, 3), breed=19
        )
        self.owner = SimpleNamespace(
            id=379, team=1, hp=18000, controlled=True, position=(1, 3, 3), breed=19
        )
        self.dragon = SimpleNamespace(
            id=3919, team=0, hp=88400, controlled=False, position=(5, 2, 3), breed=4211
        )
        self.area = {
            "uid": 8,
            "reference": 1208,
            "native_area_contract": "faV",
            "owner_id": self.owner.id,
            "executing": True,
            "cell": self.entry.position,
        }
        self.fight = SimpleNamespace(
            phase="active",
            current=self.entry,
            actors={actor.id: actor for actor in (self.entry, self.owner, self.dragon)},
            native_encounter_roles={"map_id": 1132, "player_team": 1, "npc_team": 0},
            native_effect_areas={8: self.area},
            native_retired_area_managers={},
            native_summon_registrations={
                self.dragon.id: {"authority": {"breed_id": 4211}},
            },
        )
        self.container = {
            "present": True,
            "type": 3,
            "id": 8,
            "level": 1,
            "is_spell": False,
            "protected": None,
            "native_kind": "effect_area",
        }
        self.root = EffectInvocation(
            233073,
            1,
            self.owner.id,
            self.entry.id,
            self.entry.position,
            native_retained_container=self.container,
        )
        self.dispatcher = SimpleNamespace(
            _active_activation=None,
            native_retention=SimpleNamespace(fight=self.fight),
        )
        self.definitions = {
            reference: {
                "effect_class": family,
                "parameter_count": len(parameters) // 2,
                "parameters": parameters,
                "area_class": "anA",
                "criteria": 'IsBreedId("target", 4211) or IsBreedId("target", 4220)',
                "native_target_selector": {"class": "fcE", "mask": 1 << 47},
                "children": [],
            }
            for reference, family, parameters in (
                (233074, 321, [4599.0, 0.0]),
                (270399, 304, [4614.0, 0.0, 1.0, 0.0, -1.0, 0.0]),
            )
        }

    def child(self, reference):
        self.dispatcher._active_ancestors = (233073, reference)
        return replace(
            self.root,
            reference=reference,
            native_explicit_target=True,
            native_preselected_target=False,
            wakemu_fresh_child_selection=True,
        )

    def permits(self, invocation):
        return permits_sanctuary_shell_population(
            self.dispatcher, self.definitions[invocation.reference], invocation
        )

    def eligible_targets(self, invocation):
        resolver = NativeEffectResolver(
            actors=lambda *_: self.fight.actors.values(),
            native_context=lambda *_: {
                actor.id: {
                    "bEe": True,
                    "is_eGj": True,
                    "is_eHH": True,
                    "is_Qq": False,
                    "buX": False,
                    "bcR": True,
                    "UNTARGETTABLE_BY_OTHER": False,
                }
                for actor in self.fight.actors.values()
            },
            context=lambda *_: EffectResolutionContext(
                "EFFECTS_ONLY", "immediate", "actors", True
            ),
            direct_target_policies={
                str(ref): (effect["effect_class"], False, False)
                for ref, effect in self.definitions.items()
            },
            fresh_group_population=lambda effect, candidate: (
                permits_sanctuary_shell_population(self.dispatcher, effect, candidate)
            ),
        )
        definition = self.definitions[invocation.reference]
        candidates = resolver.candidate_invocations(definition, invocation, direct=True)
        return [
            candidate.target_id
            for candidate in candidates
            if evaluate_condition(
                definition["criteria"],
                ConditionContext(
                    {
                        "target": ConditionActor(
                            actor_id=candidate.target_id,
                            breed_id=self.fight.actors[candidate.target_id].breed,
                            is_native_fighter=True,
                        )
                    }
                ),
            )
        ]

    def test_entry_reselects_minibulia_from_the_live_shell(self):
        child = self.child(233074)
        self.assertTrue(self.permits(child))
        self.assertEqual(self.eligible_targets(child), [self.dragon.id])

    def test_later_child_selects_minibulia_during_shell_retirement(self):
        retired = self.fight.native_effect_areas.pop(8)
        self.fight.native_retired_area_managers[8] = retired
        child = self.child(270399)
        self.assertTrue(self.permits(child))
        self.assertEqual(self.eligible_targets(child), [self.dragon.id])
        self.area["executing"] = False
        self.assertFalse(self.permits(child))
        self.assertEqual(self.eligible_targets(child), [])

    def test_unrelated_map_branch_or_unowned_recipient_keeps_native_selection(self):
        child = self.child(233074)
        self.fight.native_encounter_roles["map_id"] = 1133
        self.assertFalse(self.permits(child))
        self.assertEqual(self.eligible_targets(child), [])
        self.fight.native_encounter_roles["map_id"] = 1132
        self.dispatcher._active_ancestors = (233073, 233076, 233074)
        self.assertFalse(self.permits(child))
        self.dispatcher._active_ancestors = (233073, 233074)
        self.assertFalse(self.permits(replace(child, native_preselected_target=True)))
        self.entry.controlled = False
        self.assertFalse(self.permits(child))
