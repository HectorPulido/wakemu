"""The stele dialog reads the live bDS state as well as its zG options."""

import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from test_interactive_publication import frame, snapshot
from wakfu_server import dungeon_stele, world_static
from wakfu_server.application.session_private_scenes import PrivateScenesMixin
from wakfu_server.interactive_publication import InteractivePublication


class SteleWireTests(unittest.TestCase):
    MAP, OBJECT, INSTANCE = 1000, 34869, (1 << 57) + 1
    BASELINE = bytes.fromhex("01020000000602000001010001010000000000")
    ACTIVE = bytes.fromhex("01020000000602000101010001010000000000")

    def test_only_paid_object_state_precedes_panel_and_reaches_the_party(self):
        config = dict(id=22, tiers=[])
        placed = dict(map_id=self.MAP, object_id=self.OBJECT, configuration=config)
        chosen = dict(difficulty_ids=[69, 70], reward_ids=[], weight=2)
        self.assertEqual(
            world_static.dynamic_state(self.MAP, self.OBJECT), self.BASELINE
        )
        self.assertEqual(
            dungeon_stele.panel_packets(placed, None),
            [dungeon_stele.information(config)],
        )
        active = 12344, struct.pack(">qH", self.OBJECT, len(self.ACTIVE)) + self.ACTIVE
        panel = dungeon_stele.panel_packets(placed, chosen)
        self.assertEqual(panel, [active, dungeon_stele.information(config, chosen)])
        character = dict(id=17, map_id=self.MAP, instance_id=self.INSTANCE)
        runtime = Mock()
        runtime.STORE.character.return_value = character
        state = SimpleNamespace(
            character=character,
            fight=None,
            bag_session=None,
            spectator_session=None,
            generation="leader",
            account_id=4,
            body=b"",
            connection=object(),
            service="world",
        )
        packets = [(12470, b"personal inventory"), *panel]
        with patch.object(dungeon_stele, "activate", return_value=packets):
            PrivateScenesMixin.handle_haven_permissions(
                SimpleNamespace(runtime=runtime, state=state)
            )
        self.assertEqual(
            runtime.send.call_args_list,
            [call(state.connection, state.service, *packet) for packet in packets],
        )
        runtime.WORLD.emit_location.assert_called_once_with(
            self.MAP, self.INSTANCE, *active, exclude_sessions=((17, "leader"),)
        )

    def test_paid_stele_survives_movement_and_reload_only_in_its_visit(self):
        pub = InteractivePublication(
            world_static.objects, baseline_state=world_static.snapshot_state
        )
        scope = dict(
            session_id="peer",
            generation=2,
            account_id=7,
            character_id=8,
            map_id=self.MAP,
            instance_id=self.INSTANCE,
        )
        near = frame(12318, struct.pack(">ii", -39, -99))
        far = frame(12318, struct.pack(">ii", 0, 0))
        baseline = snapshot((self.OBJECT, self.BASELINE))
        paid = snapshot((self.OBJECT, self.ACTIVE))
        update = frame(
            12344, struct.pack(">qH", self.OBJECT, len(self.ACTIVE)) + self.ACTIVE
        )
        self.assertEqual(pub.transform(near + baseline, scope), near + baseline)
        self.assertEqual(pub.transform(update + baseline, scope), update)
        self.assertEqual(pub.transform(far + near + baseline, scope), far + near + paid)
        reload_map = frame(13974, b"reload")
        self.assertEqual(
            pub.transform(reload_map + near + baseline, scope), reload_map + near + paid
        )
        # A reconnect or a distant party member gets a committed update before
        # the object exists locally. Only the first real attachment is needed.
        pub.clear()
        self.assertEqual(pub.transform(far + update, scope), far)
        self.assertEqual(pub.transform(near + baseline, scope), near + paid)
        scope["instance_id"] += 1
        self.assertEqual(pub.transform(near + baseline, scope), near + baseline)
