import unittest
from unittest.mock import Mock

from wakfu_server import hunter_rotation


class HunterRotationTests(unittest.TestCase):
    def test_manual_day_only_moves_the_hunter_clock_forward(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = None
        next_day = 20788 * hunter_rotation.DAY_MS
        before = next_day - 5_000
        self.assertEqual(hunter_rotation.effective_ms(db, before), before)

        db.execute.return_value.fetchone.return_value = {"value": 20788}
        self.assertEqual(hunter_rotation.effective_ms(db, before), next_day)
        self.assertEqual(hunter_rotation.effective_ms(db, next_day), next_day)
        self.assertEqual(hunter_rotation.effective_ms(db, next_day + 1), next_day + 1)

    def test_non_integer_rotation_day_is_rejected(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = {"value": True}
        with self.assertRaisesRegex(ValueError, "Invalid local hunter rotation day"):
            hunter_rotation.effective_ms(db, 0)
