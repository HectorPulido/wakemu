"""Rii QA should wait for the matching input and its durable consequences."""

from copy import deepcopy
import struct
import unittest

from tools.rii_probe_turn import action_observed, movement_correction, owns_turn


def checkpoint():
    return dict(
        phase="active",
        turn_id=24,
        order=[7, -8],
        turn_index=0,
        runtime={"action_id": 176, "awaiting_ack": None},
        actors={"7": {"position": [19, 22, 1]}, "-8": {"position": [18, 20, 1]}},
    )


class RiiProbeTurnTests(unittest.TestCase):
    def test_first_and_later_turns_need_an_active_matching_checkpoint(self):
        snap = checkpoint()
        self.assertFalse(owns_turn(None, 7, 1))
        self.assertFalse(owns_turn(dict(snap, phase="placement", order=[]), 7, 1))
        self.assertFalse(owns_turn(dict(snap, turn_index=-1), 7, 24))
        self.assertFalse(owns_turn(dict(snap, turn_index=1), 7, 24))
        self.assertFalse(owns_turn(dict(snap, turn_id=23), 7, 24))
        self.assertFalse(owns_turn(dict(snap, runtime={"awaiting_ack": 23}), 7, 24))
        self.assertTrue(owns_turn(dict(snap, turn_id=1), 7, 1))
        self.assertTrue(owns_turn(snap, 7, 24))

    def test_stale_changes_and_foreign_corrections_do_not_confirm_movement(self):
        before = checkpoint()
        after = deepcopy(before)
        after["runtime"]["action_id"] += 2
        after["actors"]["-8"]["position"] = [19, 21, 1]
        move = struct.pack(">qiih", 7, 19, 21, 1)
        correction = struct.pack(">iqiih", 88, 7, 19, 22, 1)
        self.assertIsNone(movement_correction([(13887, correction)], 89, 7))
        self.assertIsNone(movement_correction([(13887, correction)], 88, -8))
        self.assertEqual(movement_correction([(13887, correction)], 88, 7), (19, 22, 1))
        frames = [(13624, struct.pack(">iiiq", 88, 178, -1, 7))]
        self.assertFalse(action_observed(before, after, 12161, move, 88, frames))
        after["actors"]["7"]["position"] = [19, 21, 1]
        self.assertFalse(action_observed(before, after, 12161, move, 88, []))
        self.assertTrue(action_observed(before, after, 12161, move, 88, frames))

    def test_spell_needs_its_own_animation_and_checkpoint(self):
        before = checkpoint()
        after = deepcopy(before)
        after["actors"]["-8"]["hp"] = 4
        for spell in (7967, (7 << 32) | 5562):
            body = struct.pack(">qqiih", 7, spell, 19, 21, 1)
            raw = struct.pack(">iiiqqih", 88, 182, -1, 7, spell, spell & 0xFFFF, 1)
            frames = [(12588, raw)]
            self.assertFalse(action_observed(before, before, 13260, body, 88, frames))
            self.assertFalse(action_observed(before, after, 13260, body, 89, frames))
            self.assertFalse(action_observed(before, after, 13260, body, 88, []))
            self.assertTrue(action_observed(before, after, 13260, body, 88, frames))
