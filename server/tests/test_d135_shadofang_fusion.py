"""Original D135 START trigger, Shadow selection and additive Fusion state."""
from itertools import count
from random import Random
from types import SimpleNamespace
import unittest

from wakfu_server import native_catalog
from wakfu_server.combat_active_spell import active_spell_scope
from wakfu_server.combat_conditions import ConditionActor, ConditionContext
from wakfu_server.combat_effect_dispatch import EffectDispatcher, EffectInvocation
from wakfu_server.combat_effect_resolver import (
    EffectResolutionContext,
    NativeEffectResolver,
)
from wakfu_server.combat_execution_context import constructed_execution_context
from wakfu_server.combat_ombrage_fusion import (
    fusion_candidates,
    permits_fusion_population,
)
from wakfu_server.combat_range_conditions import RangeFighter, range_count
from wakfu_server.combat_state_ledger import StateLedger
from wakfu_server.combat_stat_handler import StatExecutionContext
from wakfu_server.combat_triggered_spell_handler import NativeTriggeredSpellHandler
from wakfu_server.paths import DATA_ROOT


class D135ShadofangFusionTest(unittest.TestCase):
    def test_trigger_consumes_three_grade_six_shadows_and_applies_native_fusion(self):
        def record(document, collection, reference):
            return native_catalog.record(DATA_ROOT / document, collection, reference)

        trigger, root, group, death, grade = 268618, 268625, 268624, 268626, 268627
        effects = {
            str(reference): record(
                "native-npc-spell-effect-trees.json", "effects", reference
            )
            for reference in (trigger, root, group, death, grade)
        }
        policies = {
            reference: record(
                "native-direct-target-policies.json", "effects", reference
            )
            for reference in effects
        }
        states = {
            "states": {
                str(reference): record(
                    "combat-state-definitions.json", "states", reference
                )
                for reference in (5711, 5712)
            },
        }
        states["effects"] = {
            str(reference): record(
                "combat-state-definitions.json", "effects", reference
            )
            for state in states["states"].values()
            for reference in state["effect_ids"]
        }
        boss = SimpleNamespace(
            id=-200,
            team=0,
            breed=4770,
            controlled=False,
            hp=100,
            position=(0, 0, 0),
            physical_radius=0,
            state_ledger=StateLedger(-200),
        )
        player = SimpleNamespace(
            id=10,
            team=1,
            breed=19,
            controlled=True,
            hp=100,
            position=(2, 0, 0),
            physical_radius=0,
            state_ledger=StateLedger(10),
        )
        fight = SimpleNamespace(
            id=1,
            phase="active",
            current=boss,
            native_active_spell_id=None,
            actors={boss.id: boss, player.id: player},
            native_encounter_roles={
                "map_id": 1229,
                "monster_references": (4770,),
                "npc_team": 0,
            },
            native_npc_initialization_receipts={
                boss.id: {"ref": 4770, "initialized": True}
            },
        )
        uids = count(1)
        packets = []
        native_context_hex = constructed_execution_context().payload().hex()
        queue = []
        source_reference = trigger

        def state_range(maximum, center, reference, level, in_play, owner):
            self.assertEqual(
                (maximum, center, reference, level, in_play, owner),
                (-1, "caster", 5711, 6, True, ""),
            )
            rows = tuple(
                RangeFighter(
                    actor.position,
                    actor.physical_radius,
                    actor.team,
                    actor.hp > 0,
                    False,
                    False,
                    states=tuple(
                        (entry.reference, entry.level, entry.caster_id)
                        for entry in actor.state_ledger.entries
                    ),
                )
                for actor in fight.actors.values()
            )
            return range_count(
                rows,
                affiliation=boss.team,
                center=boss.position,
                minimum=0,
                maximum=maximum,
                in_play=in_play,
                relation="state",
                state_reference=reference,
                state_level=level,
            )

        def conditions(invocation):
            target = fight.actors[invocation.target_id]
            return ConditionContext(
                {
                    "target": ConditionActor(
                        actor_id=target.id, breed_id=target.breed, is_native_ehg=True
                    )
                },
                state_range_query=state_range,
            )

        def consume(_effect, _values, invocation):
            fight.actors[invocation.target_id].hp = 0
            return True

        def apply_grade(_effect, values, invocation):
            reference, level, _duration = values["parameters"]
            fight.actors[invocation.target_id].state_ledger.apply(
                states, reference, level, caster_id=invocation.caster_id, uid=next(uids)
            )
            return True

        def make_dispatcher(handlers, plan):
            def candidates(effect, invocation):
                actors = tuple(fight.actors.values())
                if permits_fusion_population(dispatcher, plan, effect, invocation):
                    return fusion_candidates(actors, invocation.caster_id)
                return actors

            resolver = NativeEffectResolver(
                actors=candidates,
                caster=lambda _effect, invocation: fight.actors[invocation.caster_id],
                native_context=lambda *_: {
                    identity: {
                        "bEe": True,
                        "is_eGj": True,
                        "is_eHH": True,
                        "is_Qq": False,
                        "buX": False,
                        "UNTARGETTABLE_BY_OTHER": False,
                    }
                    for identity in fight.actors
                },
                context=lambda *_: EffectResolutionContext(
                    "EFFECTS_ONLY", "immediate", "actors", True
                ),
                direct_target_policies=policies,
                fresh_group_population=lambda definition, invocation: permits_fusion_population(
                    dispatcher, plan, definition, invocation
                ),
            )
            dispatcher = EffectDispatcher(
                effects,
                handlers,
                resolve=resolver,
                condition_context=conditions,
                probability_accepts=lambda *_: True,
                group_cells=lambda *_: (),
                actor_position=lambda identity: fight.actors[identity].position,
            )
            dispatcher.native_retention = SimpleNamespace(fight=fight)
            return dispatcher

        def execute_nested(request, _effect, invocation):
            self.assertEqual(
                (request.spell_id, request.caster_id, request.cell),
                (6590, boss.id, boss.position),
            )
            queue.append(request.spell_id)
            plan = {
                "native_trigger_source_reference": source_reference,
                "spell_id": request.spell_id,
                "effect_ids": (root,),
            }
            with active_spell_scope(fight, request.spell_id, level=1):
                nested = make_dispatcher({28: consume, 304: apply_grade}, plan)
                nested.execute(
                    EffectInvocation(
                        root,
                        1,
                        boss.id,
                        invocation.target_id,
                        request.cell,
                        native_context_hex=native_context_hex,
                    )
                )

        triggered = NativeTriggeredSpellHandler(
            fight,
            packets,
            action_id=1,
            allocate_uid=lambda: next(uids),
            context=lambda *_: StatExecutionContext(True, True, None, False, None),
            authority=lambda *_: SimpleNamespace(targeting={"is_eGj": True}),
            rng=Random(8).random,
            executor=execute_nested,
        )
        outer = make_dispatcher({426: triggered}, {})

        def start():
            outer.execute(
                EffectInvocation(
                    trigger,
                    1,
                    boss.id,
                    boss.id,
                    boss.position,
                    native_context_hex=native_context_hex,
                )
            )

        for index in range(3):
            shadow = SimpleNamespace(
                id=300 + index,
                team=0,
                breed=4791,
                controlled=False,
                hp=100,
                position=(9, 9, 0),
                physical_radius=0,
                state_ledger=StateLedger(300 + index),
                native_summon_source={"ref": 4791, "caster_id": boss.id},
            )
            fight.actors[shadow.id] = shadow
            shadow.state_ledger.apply(
                states, 5711, 3, caster_id=boss.id, uid=next(uids)
            )
            start()
            self.assertEqual(len(queue), index)
            shadow.state_ledger.apply(
                states, 5711, 3, caster_id=boss.id, uid=next(uids)
            )
            if index == 0:
                source_reference = 1
                start()
                self.assertEqual(shadow.hp, 100)
                self.assertFalse(boss.state_ledger.entries)
                queue.clear()
                source_reference = trigger
            start()
            self.assertEqual(shadow.hp, 0)
            self.assertEqual(
                [(entry.reference, entry.level) for entry in boss.state_ledger.entries],
                [(5712, index + 1)],
            )
        self.assertEqual(queue, [6590, 6590, 6590])
        self.assertEqual(player.hp, 100)
