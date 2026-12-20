"""Owned turn facts never fabricate a native triggering runner."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from wakfu_server.combat_event_replay import NativeExternalEvent
from wakfu_server.combat_turn_events import (
    TURN_BOUNDARY_POLICY,
    deliver_turn_start,
    validate_turn_boundary_context,
)
from wakfu_server.combat_external_turn_recipient import (
    external_turn_caster,
    owned_turn_recipient_scope,
)


class TurnBoundaryContextTests(unittest.TestCase):
    def context(self):
        return dict(
            policy=TURN_BOUNDARY_POLICY,
            actor_id=7,
            turn_id=12,
            phase="start",
            event_id=1001,
        )

    def test_owned_delivery_keeps_null_source_and_is_once_per_turn(self):
        actor = SimpleNamespace(id=7, native_turn_suppression_bits=0)
        fight = SimpleNamespace(
            current=actor,
            phase="active",
            turn_id=12,
            native_start_event_delivered=True,
            actors={7: actor, 8: SimpleNamespace(id=8)},
        )
        events = []

        def replay(event, **kwargs):
            event.validate()
            events.append(event)
            return ()

        dispatcher = SimpleNamespace(
            native_retention=SimpleNamespace(fight=fight),
            native_clone_authority=object(),
            replay_event=replay,
        )
        deliver_turn_start(dispatcher, actor_id=7)
        self.assertEqual(
            [(e.manager_actor_id, e.channel) for e in events],
            [(7, 6), (7, 60), (7, 61), (8, 61)],
        )
        for event in events:
            self.assertIsNone(event.caster_id)
            self.assertIsNone(event.target_id)
            self.assertIsNone(event.uid)
            self.assertEqual(event.turn_boundary_context, self.context())
        with self.assertRaisesRegex(ValueError, "already delivered"):
            deliver_turn_start(dispatcher, actor_id=7)

    def test_partner_selection_requires_the_owners_end_and_a_paired_swap(self):
        from wakfu_server.combat_effect_dispatch import EffectInvocation
        from wakfu_server.combat_external_turn_recipient import (
            permits_owned_swap_population,
        )
        from wakfu_server.spell_audit import catalog

        effects = catalog()["effects"]
        dispatcher = SimpleNamespace(effects=effects)
        effect = effects["340147"]
        end = dict(self.context(), phase="end", event_id=1002)
        invocation = EffectInvocation(
            340147,
            1,
            7,
            7,
            (0, 0, -1),
            native_explicit_target=True,
            native_replayed_spell_variant=0,
            native_turn_boundary_context=end,
        )
        self.assertTrue(permits_owned_swap_population(dispatcher, effect, invocation))
        for change in (
            dict(native_turn_boundary_context=self.context()),
            dict(native_turn_boundary_context=dict(end, actor_id=8)),
            dict(native_trigger_context={}),
            dict(native_replayed_spell_variant=None),
            dict(target_id=8),
        ):
            with self.subTest(change=change):
                self.assertFalse(
                    permits_owned_swap_population(
                        dispatcher, effect, replace(invocation, **change)
                    )
                )
        self.assertFalse(
            permits_owned_swap_population(
                dispatcher, dict(effect, children=[340146, 340149]), invocation
            )
        )

    def test_foreign_actor_stale_turn_and_wrong_phase_fail(self):
        fight = SimpleNamespace(
            current=SimpleNamespace(id=7), phase="active", turn_id=12
        )
        for change in (
            {"actor_id": 8},
            {"turn_id": 11},
            {"phase": "end"},
            {"phase": []},
            {"event_id": 1002},
            {"actor_id": True},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_turn_boundary_context(
                    dict(self.context(), **change), fight=fight
                )

    def test_external_event_cannot_cross_bind_runner_or_event_type(self):
        event = NativeExternalEvent(
            7, (1001,), 61, turn_boundary_context=self.context()
        )
        event.validate()
        for changed in (
            replace(event, caster_id=7),
            replace(event, event_ids=(1002,)),
            replace(event, cast_boundary_context={}),
        ):
            with self.assertRaises(ValueError):
                changed.validate()

    def test_selector_four_uses_only_the_authenticated_owned_turn_actor(self):
        actor = SimpleNamespace(id=7)
        other = SimpleNamespace(id=8)
        fight = SimpleNamespace(
            current=actor,
            phase="active",
            turn_id=12,
            actors={7: actor, 8: other},
        )
        context = dict(
            policy=TURN_BOUNDARY_POLICY,
            actor_id=7,
            turn_id=12,
            phase="end",
            event_id=1002,
        )
        event = NativeExternalEvent(7, (1002,), 61, turn_boundary_context=context)
        event.validate()
        with self.assertRaisesRegex(ValueError, "Unattested"):
            external_turn_caster(fight, event, caster_code=4, original_caster=other.id)
        with owned_turn_recipient_scope(fight, context):
            self.assertEqual(
                external_turn_caster(
                    fight, event, caster_code=4, original_caster=other.id
                ),
                actor.id,
            )
            self.assertEqual(
                external_turn_caster(
                    fight, event, caster_code=3, original_caster=other.id
                ),
                other.id,
            )
            self.assertEqual(
                external_turn_caster(
                    fight,
                    NativeExternalEvent(7, (1002,), 61),
                    caster_code=4,
                    original_caster=other.id,
                ),
                other.id,
            )

    def test_selector_four_rejects_a_cross_bound_turn_event(self):
        actor = SimpleNamespace(id=7)
        fight = SimpleNamespace(
            current=actor, phase="active", turn_id=12, actors={7: actor}
        )
        context = dict(
            policy=TURN_BOUNDARY_POLICY,
            actor_id=7,
            turn_id=12,
            phase="end",
            event_id=1002,
        )
        event = NativeExternalEvent(7, (1001,), 61, turn_boundary_context=context)
        with owned_turn_recipient_scope(fight, context):
            with self.assertRaisesRegex(ValueError, "event mismatch"):
                external_turn_caster(fight, event, caster_code=4, original_caster=None)
