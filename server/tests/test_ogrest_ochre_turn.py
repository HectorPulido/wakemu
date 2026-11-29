"""Ochre's real turn participant does not replace its null Qe source."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

from wakfu_server.combat_challenger_condition_context import (
    challenger_condition_context,
)
from wakfu_server.combat_conditions import evaluate_condition
from wakfu_server.combat_effect_dispatch import EffectInvocation
from wakfu_server.combat_event_replay import NativeExternalEvent
from wakfu_server.combat_external_turn_recipient import owned_turn_recipient_scope
from wakfu_server.combat_ogrest_phase_controller import OGREST_LAYOUT_POLICY, POLICY
from wakfu_server.combat_turn_events import TURN_BOUNDARY_POLICY


CRITERION = 'IsChallenger("triggeringCaster")'
BOSS = -4378
CHALLENGER = 7
NPC = -9
OCHRE_UID = 41


def scenario(reference, *, phase=None, actor_id=CHALLENGER):
    from wakfu_server.combat_ogrest_phase_controller import (
        bind_ochre_turn_recipient,
        ochre_turn_challenger,
    )

    boss = SimpleNamespace(
        id=BOSS,
        ref=4378,
        breed=4378,
        team=0,
        controlled=False,
        owner_id=0,
        hp=1,
        position=(0, -31, 40),
        state_ledger=SimpleNamespace(
            entries=[
                SimpleNamespace(
                    uid=OCHRE_UID,
                    reference=4981,
                    caster_id=BOSS,
                    target_id=BOSS,
                    effect_ids=(238484, 238493),
                    level=1,
                )
            ]
        ),
    )
    player = SimpleNamespace(
        id=CHALLENGER,
        team=1,
        controlled=True,
        owner_id=101,
        hp=500,
        position=(6, -28, 40),
    )
    npc = SimpleNamespace(
        id=NPC,
        team=0,
        controlled=False,
        owner_id=0,
        hp=500,
        position=(-6, -28, 40),
    )
    actors = {actor.id: actor for actor in (boss, player, npc)}
    fight = SimpleNamespace(
        actors=actors,
        current=actors[actor_id],
        phase="active",
        turn_id=9,
        native_timeline_round=7,
        native_encounter_scene_layout={"policy": OGREST_LAYOUT_POLICY, "map_id": 1156},
        native_ogrest_phase_context={
            "policy": POLICY,
            "reference": 4378,
            "boss_id": BOSS,
            "current_phase": 4981,
            "phase_start_table": 7,
        },
        native_npc_initialization_receipts={
            BOSS: {"ref": 4378, "initialized": True},
        },
        boss_score_profile={"encounter_controller": POLICY, "player_ids": [CHALLENGER]},
        _in_play=lambda actor: actor.hp > 0,
    )
    if phase is None:
        phase = "start" if reference == 238484 else "end"
    boundary = dict(
        policy=TURN_BOUNDARY_POLICY,
        actor_id=actor_id,
        turn_id=fight.turn_id,
        phase=phase,
        event_id={"start": 1001, "end": 1002}[phase],
    )
    source = NativeExternalEvent(
        BOSS, (boundary["event_id"],), 61, turn_boundary_context=boundary
    )
    invocation = EffectInvocation(
        reference,
        1,
        BOSS,
        BOSS,
        boss.position,
        base_uid=57,
        state_uid=OCHRE_UID,
        native_turn_boundary_context=boundary,
    )
    definition = dict(
        event_caster_code=2,
        event_target_code=4 if reference == 238484 else 2,
    )
    return SimpleNamespace(
        fight=fight,
        boundary=boundary,
        source=source,
        invocation=invocation,
        definition=definition,
        bind=bind_ochre_turn_recipient,
        challenger=ochre_turn_challenger,
    )


def authority(actor):
    return SimpleNamespace(
        is_challenger=actor.id == CHALLENGER,
        native_controller_id=None,
        targeting={"is_eGj": True},
    )


class OgrestOchreTurnTests(unittest.TestCase):
    def test_missing_effect_keeps_default_context_for_ordinary_and_ochre_calls(self):
        case = scenario(238484)
        ordinary = replace(case.invocation, reference=1)
        with owned_turn_recipient_scope(case.fight, case.boundary):
            for invocation in (ordinary, case.invocation):
                with self.subTest(reference=invocation.reference):
                    self.assertIsNone(
                        challenger_condition_context(
                            case.fight, None, invocation, authority
                        )
                    )

            context = challenger_condition_context(
                case.fight, {"criteria": 'IsChallenger("target")'}, ordinary, authority
            )
            self.assertFalse(evaluate_condition('IsChallenger("target")', context))

    def test_real_ochre_start_and_end_keep_original_caster_and_null_qe(self):
        for effect, expected_recipient in ((238484, CHALLENGER), (238493, BOSS)):
            with self.subTest(effect=effect):
                case = scenario(effect)
                with owned_turn_recipient_scope(case.fight, case.boundary):
                    bound = case.bind(
                        case.fight, case.invocation, case.source, case.definition
                    )
                    self.assertEqual(bound.caster_id, BOSS)
                    self.assertEqual(bound.target_id, expected_recipient)
                    self.assertEqual(
                        bound.cell, case.fight.actors[expected_recipient].position
                    )
                    self.assertEqual(bound.state_uid, OCHRE_UID)
                    self.assertIsNone(bound.native_trigger_context)
                    self.assertIs(
                        case.challenger(case.fight, bound), case.fight.current
                    )
                    context = challenger_condition_context(
                        case.fight, {"criteria": CRITERION}, bound, authority
                    )
                    self.assertFalse(context.triggering_effect_present)
                    self.assertEqual(
                        context.actors["triggeringcaster"].actor_id, CHALLENGER
                    )
                    self.assertTrue(evaluate_condition(CRITERION, context))
                self.assertIsNone(case.source.uid)
                self.assertIsNone(case.source.source_parent_uid)
                self.assertIsNone(case.source.caster_id)
                self.assertIsNone(case.source.target_id)

    def test_npc_or_other_turn_gate_keeps_original_target(self):
        for case in (
            scenario(238484, actor_id=NPC),
            scenario(238484, actor_id=BOSS),
            scenario(238484, phase="end"),
        ):
            with self.subTest(
                actor=case.boundary["actor_id"], phase=case.boundary["phase"]
            ):
                with owned_turn_recipient_scope(case.fight, case.boundary):
                    self.assertEqual(
                        case.bind(
                            case.fight, case.invocation, case.source, case.definition
                        ),
                        case.invocation,
                    )
                    self.assertIsNone(case.challenger(case.fight, case.invocation))
                    self.assertIsNone(
                        challenger_condition_context(
                            case.fight,
                            {"criteria": CRITERION},
                            case.invocation,
                            authority,
                        )
                    )

    def test_opposing_non_challenger_does_not_satisfy_original_criteria(self):
        case = scenario(238484, actor_id=NPC)
        case.fight.current.team = 1
        with owned_turn_recipient_scope(case.fight, case.boundary):
            bound = case.bind(case.fight, case.invocation, case.source, case.definition)
            context = challenger_condition_context(
                case.fight, {"criteria": CRITERION}, bound, authority
            )
            self.assertFalse(evaluate_condition(CRITERION, context))

    def test_only_active_original_state_and_exact_native_selectors_qualify(self):
        case = scenario(238484)
        with owned_turn_recipient_scope(case.fight, case.boundary):
            wrong_carrier = replace(case.invocation, state_uid=OCHRE_UID + 1)
            for source, invocation, definition in (
                (case.source, wrong_carrier, case.definition),
                (
                    replace(case.source, manager_actor_id=NPC),
                    case.invocation,
                    case.definition,
                ),
                (
                    case.source,
                    case.invocation,
                    dict(case.definition, event_target_code=2),
                ),
            ):
                with self.subTest(
                    source=source, invocation=invocation, definition=definition
                ):
                    self.assertEqual(
                        case.bind(case.fight, invocation, source, definition),
                        invocation,
                    )
            self.assertIsNone(case.challenger(case.fight, wrong_carrier))
            with self.assertRaisesRegex(ValueError, "Unattested owned turn"):
                case.challenger(
                    case.fight,
                    replace(
                        case.invocation,
                        native_turn_boundary_context=dict(case.boundary),
                    ),
                )

            case.fight.native_ogrest_phase_context["current_phase"] = 4980
            self.assertEqual(
                case.bind(case.fight, case.invocation, case.source, case.definition),
                case.invocation,
            )
            self.assertIsNone(case.challenger(case.fight, case.invocation))
