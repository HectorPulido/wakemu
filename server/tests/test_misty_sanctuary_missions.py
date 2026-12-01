import struct
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wakfu_server.achievements import misty_sanctuary_missions as missions


class MistySanctuaryMissionTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
        self.opened = self.now - timedelta(minutes=20)
        self.store = SimpleNamespace(now=lambda: self.now)
        self.character = {
            "id": 121,
            "account_id": 18,
            "level": 241,
            "map_id": 1409,
            "instance_id": 0,
            "x": 208,
            "y": -184,
            "z": 0,
        }
        self.state = {
            "running": [490, 5469, 5471],
            "active": [490, 5332, 5469, 5471, 5472],
            "active_periods": {},
            "active_unknown": [],
            "objectives": [11332, 11411],
            "completed": [5332, 5472],
            "completion_dates": {"5472": 111},
            "tracking": [490, 5469, 5471],
            "variables": {},
            "recent": [{"id": 5472, "date_ms": 111}],
        }
        self.battle = {
            "object_id": 35125,
            "opening_id": 7,
            "actor_id": -101,
            "monster_reference": 5663,
        }
        self.win = SimpleNamespace(
            id=2024,
            phase="finished",
            winner=0,
            events=[{"kind": "death", "actor_id": -101}],
            actors={
                121: SimpleNamespace(controlled=True, team=0, owner_id=18),
                -101: SimpleNamespace(controlled=False, team=1, hp=0),
            },
        )
        self.original = [{"id": -101, "ref": 5663}]
        self.db = Mock()
        self.record = self.enterContext(patch.object(missions.storage, "store"))
        self.enterContext(
            patch.object(missions.storage, "load_locked", return_value=self.state)
        )
        self.enterContext(patch("wakfu_server.achievements.service._owner"))

    def respond(self, *rows):
        self.db.execute.return_value.fetchone.side_effect = list(rows)

    def test_admit_renews_only_its_own_cycle_and_emits_native_order(self):
        before = self.state
        before["running"].remove(5469)
        before["completed"].append(5469)
        before["completion_dates"]["5469"] = 100
        before["objectives"].append(11329)
        with patch.object(missions, "_definition", return_value={"d": 5469, "cjJ": []}):
            self.respond({"opened_at": self.opened}, {"opening_id": 7})
            packets = missions.admit(self.db, self.store, self.character, 35125, 7)
        self.assertEqual(
            packets[:2],
            [
                (13205, struct.pack(">qi", 121, 5469)),
                (13312, struct.pack(">qi", 121, 5469)),
            ],
        )
        after = self.record.call_args.args[2]
        self.assertIn(5469, after["running"])
        self.assertIn(5469, after["active"])
        self.assertNotIn(5469, after["completed"])
        self.assertNotIn(11329, after["objectives"])
        self.assertIn(11332, after["objectives"])
        self.assertIn(5472, after["completed"])
        self.assertEqual(
            self.db.execute.call_args.args[1], (35125, 7, 121, self.opened, self.now)
        )

    def test_admit_rejects_wrong_chamber_and_exact_expiry(self):
        for override in [
            {"map_id": 1401},
            {"instance_id": 11},
            {"x": 555, "y": 555},
        ]:
            with self.subTest(override=override), self.assertRaises(ValueError):
                missions.admit(
                    self.db, self.store, {**self.character, **override}, 35125, 7
                )
        self.db.execute.assert_not_called()
        self.respond({"opened_at": self.now - missions.OPEN_DURATION})
        with self.assertRaisesRegex(ValueError, "expired"):
            missions.admit(self.db, self.store, self.character, 35125, 7)
        self.record.assert_not_called()

    def test_same_opening_retry_has_no_second_start(self):
        self.respond({"opened_at": self.opened}, None, {"won_fight_id": None})
        self.assertEqual(
            missions.admit(self.db, self.store, self.character, 35125, 7), []
        )
        self.respond({"opened_at": self.opened}, None, {"won_fight_id": 2024})
        with self.assertRaisesRegex(ValueError, "already cleared"):
            missions.admit(self.db, self.store, self.character, 35125, 7)
        self.record.assert_not_called()

    def test_support_peer_without_parent_joins_without_mutating_the_journal(self):
        self.state["completed"].remove(5332)
        self.respond({"opened_at": self.opened})
        self.assertEqual(
            missions.admit(
                self.db, self.store, self.character, 35125, 7, allow_support=True
            ),
            [],
        )
        self.respond({"opened_at": self.opened})
        with self.assertRaisesRegex(ValueError, "before leading"):
            missions.admit(self.db, self.store, self.character, 35125, 7)
        self.record.assert_not_called()
        self.assertFalse(
            any("INSERT" in call.args[0] for call in self.db.execute.call_args_list)
        )

    def test_expiry_projection_keeps_other_missions_and_prior_completed_objective(self):
        self.db.execute.return_value.fetchall.return_value = [
            {"object_id": 35125, "opened_at": self.opened, "live": True},
            {"object_id": 35127, "opened_at": self.opened, "live": False},
            {"object_id": 35128, "opened_at": self.opened, "live": False},
        ]
        after, dates = missions.project(self.db, self.state, 121)
        self.assertEqual(dates, {5469: int(self.opened.timestamp() * 1000)})
        self.assertEqual(after["running"], [490, 5469])
        self.assertEqual(after["tracking"], [490, 5469])
        self.assertEqual(after["active"], [490, 5332, 5469])
        self.assertEqual(after["completed"], [5332, 5472])
        self.assertEqual(after["objectives"], [11332, 11411])
        self.assertIn(5471, self.state["running"])
        self.record.assert_not_called()

    def settlement(self):
        return missions.settle(
            self.db, self.store, self.character, self.win, self.original
        )

    def test_missing_original_death_or_invalid_operator_does_not_settle(self):
        self.respond(self.battle)
        for events in (
            [{"kind": "administrative_outcome", "command": "!winfight"}],
            [],
            [{"kind": "death", "actor_id": -102}],
        ):
            self.win.events = events
            self.db.execute.return_value.fetchone.side_effect = [self.battle]
            self.assertEqual(self.settlement(), [])
        self.win.events = [{"kind": "death", "actor_id": -101}]
        self.original[0]["id"] = -102
        self.respond(self.battle)
        self.assertEqual(self.settlement(), [])
        self.record.assert_not_called()

    def assert_registered_win_and_replay_scope(self):
        durable = {"team": 0, "status": "finished", "fight_kind": "pve"}
        opened = {
            "opened_at": self.opened,
            "admitted_at": self.now,
            "won_fight_id": None,
        }
        objective = {"d": 11329, "ckc": "", "cke": "", "ckf": []}
        definition = {
            "d": 5469,
            "native_class": "aJM",
            "aqb": False,
            "cjI": "",
            "cjW": False,
            "cjJ": [objective],
            "cjK": [],
        }
        with patch.object(missions, "_definition", return_value=definition):
            self.respond(self.battle, durable, opened)
            packets = self.settlement()
        self.assertEqual(
            packets[:2],
            [
                (13832, struct.pack(">qi", 121, 11329)),
                (
                    13422,
                    struct.pack(">qiq", 121, 5469, int(self.now.timestamp() * 1000)),
                ),
            ],
        )
        after = self.record.call_args.args[2]
        self.assertIn(5469, after["completed"])
        self.assertIn(11329, after["objectives"])
        self.assertEqual(self.db.execute.call_args.args[1], (2024, 35125, 7, 121))
        for record in (
            None,
            {**opened, "won_fight_id": 2024},
            {**opened, "opened_at": self.now - missions.OPEN_DURATION},
        ):
            self.respond(self.battle, durable, record)
            self.assertEqual(self.settlement(), [])
        self.record.assert_called_once()

    def test_registered_win_and_replay_scope(self):
        self.assert_registered_win_and_replay_scope()

    def test_qualified_winfight_settles_only_registered_timed_participation(self):
        # A fellow winner invoked the command. This character still needs its
        # own participation and a valid terminal outcome on the original golem.
        self.win.actors[122] = SimpleNamespace(controlled=True, team=0, owner_id=19)
        self.win.events = [
            {
                "kind": "administrative_outcome",
                "command": "!winfight",
                "account_id": 19,
                "character_id": 122,
                "winner": 0,
            }
        ]
        self.win.actors[-101].hp = 1
        self.respond(self.battle)
        self.assertEqual(self.settlement(), [])
        self.win.actors[-101].hp = 0
        self.respond(self.battle, None)
        self.assertEqual(self.settlement(), [])
        self.record.assert_not_called()
        self.assert_registered_win_and_replay_scope()
