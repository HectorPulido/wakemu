"""A real delivered clue starts one owner-scoped weekly objective."""

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server.achievements import combat_loot_events, red_eyes


def _definition():
    return dict(
        d=4486,
        aqb=False,
        cjI="",
        cjT=red_eyes.ANCHOR_MS,
        cjU=red_eyes.WEEK_MS // 1000,
        cjJ=[
            dict(d=9186, ckc="", cke="", ckf=[]),
            dict(d=9187, ckc="IsAchievementObjectiveComplete(9186)", cke="", ckf=[]),
            dict(d=9188, ckc="IsAchievementObjectiveComplete(9187)", cke="", ckf=[]),
        ],
        cjK=[],
    )


class RedEyesClueTests(TestCase):
    def setUp(self):
        self.character = dict(id=42, account_id=12, map_id=296, instance_id=202)
        self.clock_ms = red_eyes.ANCHOR_MS + 20 * red_eyes.WEEK_MS
        self.store = MagicMock()
        self.store.now.return_value = datetime.fromtimestamp(
            self.clock_ms / 1000, tz=timezone.utc
        )
        self.db = MagicMock()
        self.state = dict(
            variables={},
            objectives=[],
            running=[],
            completed=[],
            tracking=[],
            recent=[],
            completion_dates={},
        )

    def test_no_delivered_stasis_clue_produces_no_activation(self):
        self.db.execute.return_value.fetchone.return_value = None
        with patch.object(red_eyes.storage, "load_locked") as load:
            self.assertEqual(
                red_eyes.settle_clue(self.db, self.store, self.character, 55), []
            )
        load.assert_not_called()

    def test_drop_hook_opens_once_uses_current_week_and_allows_native_run_retry(self):
        self.db.execute.return_value.fetchone.return_value = {"stasis": "3"}
        with (
            patch.object(red_eyes, "_last", return_value=None) as last,
            patch.object(
                red_eyes.lifecycle, "_native", return_value={4486: _definition()}
            ),
            patch.object(
                red_eyes.storage, "load_locked", return_value=self.state
            ) as load,
            patch.object(red_eyes.storage, "record_event", return_value=True) as record,
            patch.object(red_eyes.storage, "store") as save,
            patch.object(combat_loot_events, "indexed_references", return_value=[]),
        ):
            packets = combat_loot_events.settle_received(
                self.db, self.store, self.character, fight_id=55
            )
            self.assertTrue(packets)
            after = save.call_args.args[2]
            self.assertEqual(after["running"], [4486])
            self.assertEqual(after["objectives"], [9186])
            self.assertEqual(after["completed"], [])
            self.assertEqual(record.call_args_list[0].args[2], "red-eyes:20:clue")
            self.assertEqual(
                record.call_args_list[1].args[2], "red-eyes:20:clue:run:202"
            )
            proof = record.call_args_list[1].args[3]
            self.assertEqual((proof["fight_id"], proof["stasis"]), (55, 3))

            self.db.execute.return_value.fetchone.return_value = {"payload": proof}
            self.assertEqual(
                red_eyes.current_clue(
                    self.db, self.store, self.character, instance_id=202
                ),
                proof,
            )
            self.assertIsNone(
                red_eyes.current_clue(
                    self.db, self.store, self.character, instance_id=203
                )
            )

            last.return_value = {"cycle_index": 20, "completed_at_ms": None}
            load.return_value = after
            self.db.execute.return_value.fetchone.return_value = {"stasis": "3"}
            self.assertEqual(
                red_eyes.settle_clue(
                    self.db, self.store, dict(self.character, instance_id=203), 56
                ),
                [],
            )
            save.assert_called_once()
            self.assertEqual(record.call_args.args[2], "red-eyes:20:clue:run:203")

            last.return_value = {
                "cycle_index": 19,
                "completed_at_ms": self.clock_ms - 1,
            }
            load.return_value = dict(
                after, running=[], completed=[4486], objectives=[9186, 9187, 9188]
            )
            packets = red_eyes.settle_clue(self.db, self.store, self.character, 57)
            self.assertEqual(packets[0][0], 13205)
            self.assertEqual(save.call_args.args[2]["objectives"], [9186])
