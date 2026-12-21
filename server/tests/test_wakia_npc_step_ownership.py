from copy import deepcopy
import unittest

from wakfu_server.combat_movement_payment_events import (
    committed_step_payment,
    consume_step_payment,
)
from wakfu_server.combat_owned_movement_step import npc_step_preview, owns_step_preview
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_state import Actor, Fight


class NpcStepOwnershipTests(unittest.TestCase):
    def setUp(self):
        mover = Actor(7, 0, (0, 0, 0), 100, 6, 6, 20, 60, 3, True)
        enemy = Actor(8, 1, (1, 0, 0), 100, 6, 6, 10, 60)
        destination = (0, 1, 0)
        fight = Fight(
            2,
            [mover, enemy],
            {mover.position, enemy.position, destination},
            {0: {mover.position}, 1: {enemy.position}},
        )
        fight.ready(3)
        self.runtime = RuntimeMessages(fight)
        self.child = deepcopy(self.runtime)
        self.fight = self.child.fight
        actor = self.fight.current
        actor.position = destination
        actor.mp -= 1
        with committed_step_payment(
            self.fight,
            actor,
            origin=mover.position,
            destination=destination,
            index=0,
            ap_before=actor.ap,
            mp_before=actor.mp + 1,
            ap_paid=0,
            mp_paid=1,
        ):
            self.payment = consume_step_payment(
                self.fight, actor_id=actor.id, origin=mover.position, path=[destination]
            )

    def test_only_this_fork_and_payment_are_owned_until_exception(self):
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with npc_step_preview(
                self.runtime, self.child, self.payment, enabled=True
            ) as owned:
                self.assertTrue(owned)
                self.assertTrue(owns_step_preview(self.fight, self.payment))
                self.assertFalse(owns_step_preview(self.runtime.fight, self.payment))
                with npc_step_preview(
                    self.runtime, self.child, self.payment, enabled=True
                ) as nested:
                    self.assertFalse(nested)
                raise RuntimeError("cancel")
        self.assertFalse(owns_step_preview(self.fight, self.payment))
        with npc_step_preview(
            self.runtime, self.child, self.payment, enabled=True
        ) as owned:
            self.assertTrue(owned)

    def test_shared_disabled_or_foreign_fork_keeps_copy(self):
        for source, candidate, enabled in (
            (self.child, self.child, True),
            (self.runtime, self.child, False),
            (self.runtime, deepcopy(self.child), True),
            (RuntimeMessages(self.fight), self.child, True),
        ):
            with npc_step_preview(
                source, candidate, self.payment, enabled=enabled
            ) as owned:
                self.assertFalse(owned)
                self.assertFalse(owns_step_preview(self.fight, self.payment))

    def test_special_fights_keep_copy(self):
        for attr in (
            "native_order_trial",
            "native_dj_dance",
            "native_pointer_checkpoint",
        ):
            with self.subTest(attr=attr):
                setattr(self.fight, attr, object())
                with npc_step_preview(
                    self.runtime, self.child, self.payment, enabled=True
                ) as owned:
                    self.assertFalse(owned)
                delattr(self.fight, attr)

    def test_missing_or_published_payment_keeps_copy(self):
        self.payment.publication.append(object())
        for payment in (None, object(), self.payment):
            with npc_step_preview(
                self.runtime, self.child, payment, enabled=True
            ) as owned:
                self.assertFalse(owned)
