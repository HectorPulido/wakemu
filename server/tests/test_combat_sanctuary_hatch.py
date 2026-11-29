from dataclasses import replace
from types import SimpleNamespace
import unittest

from wakfu_server.combat_effect_dispatch import EffectInvocation
from wakfu_server.combat_effect_resolver import (
    EffectResolutionContext,
    NativeEffectResolver,
)
from wakfu_server.combat_scene_area_states import rebind_scene_recipient
from wakfu_server.combat_summon import SummonSpecification
from wakfu_server.combat_summon_codec import summon_application
from wakfu_server.spell_audit import states_catalog


class SanctuaryHatchTests(unittest.TestCase):
    def setUp(self):
        self.phase_effect = states_catalog()["effects"]["217094"]
        self.egg = SimpleNamespace(id=-20, hp=0, team=1, position=(-33, -72, 27))
        self.dragon = SimpleNamespace(id=25, hp=88400, team=1, position=(-33, -72, 27))
        self.parent = EffectInvocation(
            217089,
            1,
            self.egg.id,
            self.egg.id,
            self.egg.position,
            state_uid=50,
            native_trigger_context={"target_id": self.egg.id},
        )
        self.child = replace(
            self.parent,
            reference=217094,
            native_explicit_target=True,
            wakemu_fresh_child_selection=True,
        )
        self.fight = SimpleNamespace(
            id=100,
            actors={self.egg.id: self.egg, self.dragon.id: self.dragon},
            native_npc_initialization_receipts={self.egg.id: {"ref": 4400}},
            native_summon_registrations={
                self.dragon.id: {
                    "caster_id": self.egg.id,
                    "authority": {"breed_id": 4211},
                }
            },
            native_summon_creation_deliveries={},
        )
        self.dispatcher = SimpleNamespace(
            _active_activation=(self.parent, None, None, None),
            native_retention=SimpleNamespace(fight=self.fight, action_id=9),
        )

    def add_birth(self, *, action=9, effect=238804):
        opcode, packet = summon_application(
            self.fight.id,
            action,
            uid=21,
            base_uid=21,
            effect_reference=effect,
            caster_id=self.egg.id,
            cell=self.egg.position,
            specification=SummonSpecification(4211, 208, True, 3, 1, "current", 1),
            actor_id=self.dragon.id,
            obstacle_index=13,
            properties=(121,),
            timing_payload=b"",
        )
        self.fight.native_summon_creation_deliveries[self.dragon.id] = {
            "opcode": opcode,
            "payload_hex": packet.hex(),
        }

    def select(self, *, ancestors=(217089,)):
        return rebind_scene_recipient(
            self.dispatcher, self.phase_effect, self.child, ancestors
        )

    def test_hatch_phase_keeps_the_original_invocation_except_its_recipient(self):
        self.add_birth()
        invocation = self.select()
        self.assertEqual(
            invocation,
            replace(
                self.child,
                target_id=self.dragon.id,
                cell=self.dragon.position,
                native_preselected_target=True,
            ),
        )
        resolver = NativeEffectResolver(
            actors=lambda *_: self.fight.actors.values(),
            native_context=lambda *_: self.fail("The receipt selects the native PV"),
            context=lambda *_: EffectResolutionContext(
                "EFFECTS_ONLY", "immediate", "actors", True
            ),
        )
        targets = resolver(self.phase_effect, invocation)
        self.assertEqual([target.target_id for target in targets], [self.dragon.id])

    def test_birth_must_match_the_current_hatch_action_and_source(self):
        self.assertIs(self.select(), self.child)
        self.add_birth(action=8)
        self.assertIs(self.select(), self.child)
        self.add_birth(effect=309021)
        self.assertIs(self.select(), self.child)
        self.add_birth()
        self.assertIs(self.select(ancestors=(81742,)), self.child)
