from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.achievements import madrague_dialogue as madrague
from wakfu_server.achievements import recurring_turnin


class MadragueDialogueTests(TestCase):
    START = 1816682400000
    END = 1819706400000

    def test_native_event_window_is_strict_at_both_boundaries(self):
        self.assertFalse(madrague.event_window_open(self.START))
        self.assertTrue(madrague.event_window_open(self.START + 1))
        self.assertTrue(madrague.event_window_open(self.END - 1))
        self.assertFalse(madrague.event_window_open(self.END))

    def test_fallback_placement_is_pinned_to_native_speaker_and_walkable_cell(self):
        self.assertEqual(madrague.PLACEMENT["reference_id"], 4016)
        self.assertEqual(madrague.PLACEMENT["action_ids"], [754])
        self.assertEqual(
            (
                madrague.PLACEMENT["map_id"],
                madrague.PLACEMENT["x"],
                madrague.PLACEMENT["y"],
                madrague.PLACEMENT["z"],
            ),
            (527, -9, 3, 3),
        )
        self.assertTrue(madrague.qualified_placement(madrague.PLACEMENT))
        changed = dict(madrague.PLACEMENT, x=-12)
        self.assertFalse(madrague.qualified_placement(changed))

    def test_2893_start_preserves_existing_legacy_running_and_completed_state(self):
        store = Mock()
        character = {"id": 10, "account_id": 20, "level": 10}
        definition = {"d": madrague.QUEST_SHELLS}
        for field in ("running", "completed", "active_unknown"):
            state = {
                "running": [],
                "completed": [],
                "active_unknown": [],
                "active": [madrague.QUEST_SHELLS],
                "active_periods": {},
                "tracking": [],
                "variables": {},
                "objectives": [],
                "recent": [],
                "completion_dates": {},
            }
            state[field] = [madrague.QUEST_SHELLS]
            with self.subTest(field=field):
                self.assertEqual(
                    madrague._start_shells(
                        Mock(),
                        store,
                        character,
                        definition,
                        state,
                        self.START + 1,
                    ),
                    [],
                )

    def test_2893_admission_requires_native_active_calendar_and_eligibility(self):
        character = {"id": 10, "account_id": 20, "level": 10}
        state = {
            "running": [],
            "completed": [],
            "active_unknown": [],
            "active": [madrague.QUEST_SHELLS],
            "active_periods": {},
            "tracking": [],
            "variables": {},
            "objectives": [],
            "recent": [],
            "completion_dates": {},
        }
        db = Mock()
        db.execute.return_value.fetchone.return_value = None
        with (
            patch.object(madrague, "_native_criteria", return_value=False),
            patch.object(madrague.storage, "record_event") as record,
            patch.object(madrague.storage, "store") as persist,
        ):
            self.assertEqual(
                madrague._start_shells(
                    db,
                    Mock(),
                    character,
                    {"d": madrague.QUEST_SHELLS},
                    state,
                    self.START + 1,
                ),
                [],
            )
            record.assert_not_called()
            persist.assert_not_called()

    def test_native_repeat_guard_does_not_reopen_imported_completed_quest(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = None
        state = {
            "running": [],
            "completed": [madrague.QUEST_FINE],
            "tracking": [],
            "variables": {},
            "objectives": [],
            "recent": [],
            "completion_dates": {},
        }
        definition = {
            "d": madrague.QUEST_FINE,
            "cjP": 10,
            "cjT": self.START,
            "cjU": 86400,
            "aqb": False,
            "cjJ": [{"d": madrague.OBJECTIVE_FINE, "ckf": []}],
        }
        self.assertFalse(
            recurring_turnin.can_offer(
                db,
                {"id": 10, "level": 10},
                definition,
                madrague.CYCLE,
                now_ms=self.START + 1,
                state=state,
            )
        )


if __name__ == "__main__":
    import unittest

    unittest.main()
