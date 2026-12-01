"""Only an examination on the installed public crash marker opens 5697."""

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.achievements import spirit_glimmer_investigation as glimmer


class SpiritGlimmerInvestigationTests(TestCase):
    def test_selected_marker_earns_only_the_first_objective_and_replays_safely(self):
        db, store = Mock(), Mock()
        store.now.return_value = datetime(2026, 11, 30, tzinfo=timezone.utc)
        character = {
            "id": 78,
            "account_id": 17,
            "level": 96,
            "map_id": 504,
            "instance_id": 0,
            "x": 54,
            "y": -28,
            "z": 0,
        }
        state = {
            "running": [],
            "completed": [],
            "objectives": [],
            "variables": {},
            "tracking": [],
        }
        definition = {
            "d": 5697,
            "native_class": "aJM",
            "aqb": False,
            "cjI": "GetRealLevel() >= 96",
            "cjJ": [
                {"d": 11662, "ckc": "", "cke": "", "ckf": []},
                {
                    "d": 11663,
                    "ckc": "IsAchievementObjectiveComplete(11662)",
                    "cke": "",
                    "ckf": [],
                },
            ],
        }
        with (
            patch.object(glimmer, "_enabled", return_value=True) as enabled,
            patch.object(glimmer, "_definition", return_value=definition),
            patch.object(glimmer.storage, "load_locked", return_value=state) as load,
            patch.object(glimmer.storage, "record_event", return_value=True) as event,
            patch.object(glimmer.mission_dependencies, "settle") as settle,
        ):
            for invalid in (
                {"level": 95},
                {"x": 55},
                {"map_id": 1476},
                {"instance_id": 17},
                {"z": 8},
            ):
                with self.subTest(invalid=invalid):
                    with self.assertRaises(ValueError):
                        glimmer.investigate(db, store, {**character, **invalid})
            enabled.return_value = False
            with self.assertRaises(ValueError):
                glimmer.investigate(db, store, character)
            load.assert_not_called()
            event.assert_not_called()

            enabled.return_value = True
            settle.return_value = {"packets": [(100, b"x")]}
            self.assertEqual(glimmer.investigate(db, store, character), [(100, b"x")])
            after, rewards, objectives, completed = settle.call_args.args[4]
            self.assertEqual(after["running"], [5697])
            self.assertEqual(after["objectives"], [11662])
            self.assertEqual((rewards, objectives, completed), ([], [11662], []))
            self.assertEqual(event.call_args.args[1:3], (78, glimmer.EVENT))
            self.assertEqual(event.call_args.args[3]["position"], [54, -28, 0])
            load.return_value = after
            self.assertEqual(glimmer.investigate(db, store, character), [])
            event.assert_called_once()
            settle.assert_called_once()
