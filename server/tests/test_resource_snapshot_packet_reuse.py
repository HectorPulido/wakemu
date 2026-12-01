"""Identical visible planting rows share native packet encoding across peers."""

import unittest
from unittest.mock import patch

from wakfu_server import scene_wire_native


class ResourceSnapshotPacketReuseTests(unittest.TestCase):
    def test_burst_reuses_identical_packets_and_encodes_changed_rows(self):
        resource = dict(resource_reference=4275, x=-21, y=20, z=-3, stage=1)
        other = dict(resource, x=3, y=1)
        visible = [(-2, 1), (-1, 1)]
        expected = scene_wire_native.resource_packets([resource, other], visible)

        with patch.object(
            scene_wire_native, "_call", wraps=scene_wire_native._call
        ) as call:
            for player in range(32):
                result = scene_wire_native.resource_packets(
                    [resource.copy(), other.copy()],
                    visible if player % 2 else reversed(visible),
                    share_snapshot=True,
                )
                self.assertEqual(result, expected)
                result.clear()
            self.assertEqual(call.call_count, 1)

            grown = scene_wire_native.resource_packets(
                [dict(resource, stage=2), other], visible, share_snapshot=True
            )
            self.assertNotEqual(grown, expected)
            self.assertEqual(len(grown), 1)
            self.assertEqual(
                scene_wire_native.resource_packets(
                    [other], visible, share_snapshot=True
                ),
                [],
            )
            self.assertEqual(call.call_count, 3)
            with self.assertRaises(ValueError):
                scene_wire_native.resource_packets(
                    [dict(resource, stage=True), other], visible, share_snapshot=True
                )
