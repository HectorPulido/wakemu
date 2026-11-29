"""Timed Pandalucia listening follows the original center-only approach mask."""

import json
from pathlib import Path
import unittest

from tools import publish_native_generic_rewards as publisher


_PROFILE = (
    Path(__file__).parents[1]
    / "wakfu_server/maps/native_generic_profiles/pandalucia-field-investigations.json"
)


class PandaluciaListeningApproachesTests(unittest.TestCase):
    def test_only_the_three_listening_sources_accept_their_exact_center(self):
        entries = json.loads(_PROFILE.read_bytes())["entries"]
        for entry in entries:
            source = entry["source"]
            center = [int(source[axis]) for axis in ("x", "y", "z")]
            with self.subTest(object_id=source["id"]):
                rule, _, _, _ = publisher._records(entry)
                self.assertEqual(rule["group_cog"], 5000)
                if source["id"] in (32105, 32106, 32107):
                    self.assertEqual(entry["approaches"], [center])
                    for offset in ([1, 0, 0], [0, 0, 1]):
                        point = [axis + delta for axis, delta in zip(center, offset)]
                        with self.assertRaisesRegex(ValueError, "approach"):
                            publisher._records(dict(entry, approaches=[point]))
                    payload = bytearray.fromhex(source["payload_hex"])
                    payload[31:33] = b"\x00\x01"
                    changed = dict(
                        entry, source=dict(source, payload_hex=payload.hex())
                    )
                    with self.assertRaisesRegex(ValueError, "original center mask"):
                        publisher._records(changed)
                else:
                    with self.assertRaisesRegex(ValueError, "approach"):
                        publisher._records(dict(entry, approaches=[center]))
