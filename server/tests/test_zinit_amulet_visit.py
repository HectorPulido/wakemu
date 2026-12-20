"""The Bilbyza storeroom shares its owned visit with the existing Show."""

import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import dungeon_runtime, owned_story_mechanics
from wakfu_server.achievements import storage
from wakfu_server.application import owned_story_dispatch


class ZinitAmuletVisitTests(unittest.TestCase):
    def setUp(self):
        profiles = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_story_profiles"
        )
        self.configuration = json.loads(
            (profiles / "bilbyza-stage-554.configuration.v4.json").read_text()
        )
        self.geometry = json.loads(
            (profiles / "bilbyza-stage-554.exploration.json").read_text()
        )
        self.configuration["topology"]["exploration_geometry"] = self.geometry
        self.story = self.configuration["topology"]["owned_story_controller"]
        self.owner = dict(
            id=741, account_id=1, map_id=554, instance_id=101, x=-7, y=1, z=1
        )

    def test_attendant_moves_only_for_running_amulet_quest(self):
        effect, *_ = self.story["steps"][-1]["effects"]
        self.assertEqual(effect["position"], [102, 0, 0])
        self.assertEqual(
            owned_story_mechanics._escort_floor(self.geometry, [102, 0, 2]), (102, 0, 2)
        )
        execute = owned_story_mechanics.executor(self.story)
        for running, completed, eligible in (
            ([1270], [], False),
            ([3229, 1270], [], True),
            ([3229], [], True),
            ([1271], [3229], False),
        ):
            with (
                self.subTest(running=running),
                patch.object(
                    storage,
                    "load_locked",
                    return_value=dict(running=running, completed=completed),
                ),
                patch.object(
                    dungeon_runtime,
                    "configuration_for_instance",
                    return_value=(None, self.configuration),
                ) as configuration,
            ):
                db, store, owner = Mock(), Mock(), self.owner.copy()
                db.execute.return_value.rowcount = 1
                if eligible:
                    self.assertEqual(
                        execute(db, store, owner, [effect]),
                        [(13259, struct.pack(">qiihBB", 741, 102, 0, 2, 0, 0))],
                    )
                    configuration.assert_called_once_with(db, 101)
                    db.execute.assert_called_once()
                    sql, args = db.execute.call_args.args
                    self.assertIn("AND x=%s AND y=%s AND z=%s", sql)
                    self.assertEqual(args, (102, 0, 2, 741, 1, 554, 101, -7, 1, 1))
                    self.assertEqual(owner, dict(self.owner, x=102, y=0, z=2))
                else:
                    with self.assertRaisesRegex(ValueError, "active artifact quest"):
                        execute(db, store, owner, [effect])
                    configuration.assert_not_called()
                    db.execute.assert_not_called()

    def test_escort_refuses_ambiguous_disconnected_or_stale_landings(self):
        db = Mock()
        owner = self.owner.copy()
        edges = self.geometry["edges"]
        with patch.object(
            dungeon_runtime,
            "configuration_for_instance",
            return_value=(None, self.configuration),
        ):
            for changed in (
                edges + [[[101, 0, 1], [102, 0, 3]]],
                [edge for edge in edges if edge != [[102, 0, 0], [101, 0, 1]]],
                [edge for edge in edges if edge[1] != [102, 0, 2]],
            ):
                with (
                    patch.dict(self.geometry, edges=changed),
                    self.assertRaisesRegex(ValueError, "unambiguous"),
                ):
                    owned_story_mechanics.move(db, owner, [102, 0, 0], escort=True)
            with self.assertRaisesRegex(ValueError, "no published map surface"):
                owned_story_mechanics.move(db, owner, [102, 0, 99], escort=True)
            db.execute.assert_not_called()
            db.execute.return_value.rowcount = 0
            with self.assertRaisesRegex(ValueError, "lost its committed position"):
                owned_story_mechanics.move(db, owner, [102, 0, 0], escort=True)
            self.assertEqual(owner, self.owner)
            db.execute.return_value.rowcount = 1
            self.assertEqual(
                owned_story_mechanics.move(db, owner, [102, 0, 0], direction=5),
                (13530, struct.pack(">qiihBi", 741, 102, 0, 0, 5, -1)),
            )
            self.assertEqual(owner, dict(self.owner, x=102, y=0, z=0))

    def test_chest_uses_native_reward_dispatch_inside_show_instance(self):
        state = SimpleNamespace(
            opcode=12870, character=self.owner, body=struct.pack(">qHH", 27669, 0, 0)
        )
        store = Mock()
        context = Mock()
        context.__enter__ = Mock(return_value=Mock())
        context.__exit__ = Mock(return_value=False)
        store.connection.return_value = context
        session = SimpleNamespace(state=state, runtime=SimpleNamespace(STORE=store))
        with patch.object(
            owned_story_dispatch, "_configuration", return_value=self.configuration
        ):
            self.assertFalse(owned_story_dispatch._handle_interaction(session))
