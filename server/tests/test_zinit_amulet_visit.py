"""The Bilbyza storeroom shares its owned visit with the existing Show."""

import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import owned_story_mechanics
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
        self.story = self.configuration["topology"]["owned_story_controller"]
        self.owner = dict(
            id=741, account_id=1, map_id=554, instance_id=101, x=-7, y=1, z=1
        )

    def test_attendant_moves_only_for_running_amulet_quest(self):
        effect, *_ = self.story["steps"][-1]["effects"]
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
                    owned_story_mechanics, "move", return_value=(13530, b"position")
                ) as move,
            ):
                db, store = Mock(), Mock()
                if eligible:
                    self.assertEqual(
                        execute(db, store, self.owner, [effect]), [(13530, b"position")]
                    )
                    move.assert_called_once_with(db, self.owner, [102, 0, 0])
                else:
                    with self.assertRaisesRegex(ValueError, "active artifact quest"):
                        execute(db, store, self.owner, [effect])
                    move.assert_not_called()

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
