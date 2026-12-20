"""Native account chest CLOSE ends the occupation without editing furniture."""

import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from wakfu_server import world_static
from wakfu_server.achievements import neo_intro_5609
from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session_private_scenes import PrivateScenesMixin
from wakfu_server.haven_bag import HavenBagSession
from wakfu_server.haven_ranch import RanchSession


class HavenChestCloseTests(unittest.TestCase):
    def setUp(self):
        self.owner = dict(
            id=1830, account_id=1746, map_id=527, instance_id=0, x=0, y=0, z=0
        )
        bag = HavenBagSession(self.owner)
        self.app = PrivateScenesMixin()
        self.app.runtime = Mock(world_static=world_static)
        self.app.state = self.state = SimpleNamespace(
            opcode=12870,
            body=struct.pack(">qHH", 13261, 13, 0),
            account_id=1746,
            connection=object(),
            service="world",
            bag_session=bag,
            ranch_session=None,
            character=bag.inside,
            chest_opening=uuid.uuid4(),
        )

    def test_installed_bag_and_ranch_end_once_and_ignore_duplicate(self):
        bag = self.state.bag_session
        ranch = RanchSession(
            bag,
            bag.inside,
            dict(biome_id=1, map_id=1440, x=25, y=8, z=0),
            lease="session",
            now_ms=1000,
        )
        for scene, child, target in ((bag, None, 13261), (ranch, ranch, 36088)):
            with self.subTest(target=target):
                self.state.character = scene.inside
                self.state.ranch_session = child
                self.state.chest_opening = uuid.uuid4()
                self.state.body = struct.pack(">qHH", target, 13, 0)
                self.app.runtime.reset_mock()
                for _ in range(2):
                    self.assertIs(
                        self.app.handle_world_interaction(), DispatchResult.CONTINUE
                    )
                    self.assertIsNone(self.state.chest_opening)
                self.app.runtime.send.assert_called_once_with(
                    self.state.connection,
                    "world",
                    12088,
                    struct.pack(">BhqI", 2, 31, 1830, 0),
                )

    def test_other_targets_malformed_and_unowned_closes_continue_normal_dispatch(self):
        # Stop at the next handler to verify the request has not been intercepted.
        token = self.state.chest_opening
        for target, action, parameter in (
            (36088, 13, 0),
            (13261, 13, 1),
            (13261, 12, 0),
            (13261, 23, 0),
        ):
            self.state.body = struct.pack(">qHH", target, action, parameter)
            with patch.object(
                neo_intro_5609, "handle_ship_board", return_value=True
            ) as next_handler:
                self.app.handle_world_interaction()
                next_handler.assert_called_once_with(self.app)
        self.state.body = struct.pack(">qHH", 13261, 13, 0)
        self.state.character = dict(self.state.character, instance_id=999)
        with patch.object(
            neo_intro_5609, "handle_ship_board", return_value=True
        ) as next_handler:
            self.app.handle_world_interaction()
            next_handler.assert_called_once_with(self.app)
        self.assertIs(self.state.chest_opening, token)
        self.app.runtime.send.assert_not_called()
