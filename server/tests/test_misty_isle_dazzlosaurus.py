import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import misty_isle_dazzlosaurus as walk
from wakfu_server import misty_isle_egg_cavern as cavern
from wakfu_server.achievements import mission_toolkit, mission_toolkit_planner
from wakfu_server.storage import native_catalog


class MistyIsleDazzlosaurusTest(TestCase):
    @classmethod
    def setUpClass(cls):
        profiles = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/achievements/mission_profiles"
        )
        cls.route = json.loads(
            (profiles / "misty-isle-dazzlosaurus-route.json").read_text()
        )
        cls.victory = json.loads(
            (profiles / "misty-isle-side-receipts.json").read_text()
        )
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            cls.native = mission_toolkit.definitions(db, cls.route)
            cls.native_victory = mission_toolkit.definitions(db, cls.victory)

    def setUp(self):
        self.journal = dict(
            running=[5340],
            completed=[5332, 5339],
            objectives=[],
            tracking=[],
            variables={},
            recent=[],
            completion_dates={},
        )
        self.store = MagicMock()
        self.actor = dict(id=7, account_id=9, instance_id=0, level=230)

    def plan(self, character, kind, reference, *, profile=None, definitions=None):
        after, rewards, objectives, _ = mission_toolkit_planner.plan(
            self.journal,
            self.native if definitions is None else definitions,
            self.route if profile is None else profile,
            dict(kind=kind, reference=reference, quantity=1),
            character=character,
            store=self.store,
            now_ms=1,
        )
        self.journal.update(after)
        return objectives, rewards

    def apply_event(self, _db, _store, character, token, kind, reference):
        return self.plan(character, kind, reference)[0]

    def test_entering_native_footprint_counts_only_with_committed_endpoint(self):
        trigger = (-68, -206, 0)
        far = (-67, -206, 0)
        self.assertEqual(walk.footprint(), {(-68, y, 0) for y in range(-207, -203)})
        self.assertIsNone(walk.ending([trigger, far]))
        self.assertIsNone(walk.ending([trigger, trigger]))
        self.assertEqual(walk.ending([far, trigger, far]), far)
        self.store.character.return_value = dict(
            self.actor, map_id=1401, x=far[0], y=far[1], z=far[2]
        )
        with (
            patch.object(walk, "_idle"),
            patch.object(walk.storage, "load_locked", return_value=self.journal),
            patch.object(walk.mission_toolkit, "settle", side_effect=self.apply_event),
        ):
            self.assertEqual(walk.settle(self.store, 9, "selected", 7, trigger), [])
            self.assertEqual(walk.settle(self.store, 9, "selected", 7, far), [11298])
            self.assertEqual(walk.settle(self.store, 9, "selected", 7, far), [])

    def test_return_report_requires_dungeon_victory_and_completes_once(self):
        interior = dict(self.actor, map_id=1436, x=0, y=-9, z=0)
        self.store.character.return_value = interior

        def receive(command):
            return cavern.receive(
                self.store,
                9,
                "selected",
                interior,
                command,
                loaded=True,
                blocked=False,
            )

        def dungeon_win():
            return self.plan(
                dict(self.actor, map_id=1416, instance_id=17),
                "dungeon_completed",
                197,
                profile=self.victory,
                definitions=self.native_victory,
            )[0]

        with (
            patch.object(cavern, "_idle"),
            patch.object(cavern, "_payment") as pay,
            patch.object(cavern.storage, "load_locked", return_value=self.journal),
            patch.object(cavern.storage, "record_event", return_value=True) as receipt,
            patch(
                "wakfu_server.misty_isle_forest_orb.grant_for_report",
                return_value=["orb"],
            ) as grant_orb,
            patch.object(
                cavern.mission_toolkit, "settle", side_effect=self.apply_event
            ),
        ):
            self.assertEqual(dungeon_win(), [])
            self.journal["objectives"].append(11298)
            self.assertFalse(receive("!supplies dungeon-report")[0])
            self.assertEqual(dungeon_win(), [11299])
            self.assertIn("dungeon-report", receive("!supplies")[1][0])
            self.assertEqual(receive("!supplies dungeon-report")[0], [11300, "orb"])
            self.assertEqual(receive("!supplies dungeon-report")[0], [])
            self.assertIn(5340, self.journal["completed"])
            receipt.assert_called_once()
            self.assertEqual(receipt.call_args.args[-1]["quest_id"], 5340)
            pay.assert_not_called()
            grant_orb.assert_called_once()
