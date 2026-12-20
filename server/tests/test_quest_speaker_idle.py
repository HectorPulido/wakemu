"""The format 11 idle may differ from the signed conversation direction."""

import struct
import unittest
from copy import deepcopy

from wakfu_server import npc_world, quest_npc


class QuestSpeakerIdleTests(unittest.TestCase):
    def test_single_idle_speakers_keep_their_signed_placement(self):
        publication = quest_npc._reviewed_source()
        visuals = {s["ref"]: s["visual_id"] for s in npc_world.catalog()["speakers"]}
        # (speaker, map): visual, signed direction, packet direction, placements
        cases = {
            (3873, 999): (1300079, 5, 1, 1),  # Botan Ficus
            (5317, 1309): (1300104, 5, 1, 1),
            (5622, 1401): (1115205622, 5, 1, 3),
            (5902, 1360): (1300059, 0, 1, 1),
            (5412, 1360): (1110805412, 0, 1, 1),
            (5905, 1374): (1110805412, 0, 1, 1),
            (1548, 1244): (1300045, 0, 1, 1),
            # Direction 3 mirrors the existing idle for these two models.
            (1740, 527): (1300059, 3, 3, 1),
            (5412, 455): (1110805412, 3, 3, 1),
            # Other models keep the same directions that needed fallback above.
            (5084, 1253): (117905084, 5, 5, 1),
            (5903, 1492): (30, 0, 0, 1),
        }
        for (ref, world), (visual, signed, facing, count) in cases.items():
            with self.subTest(reference=ref, map_id=world):
                sources = [
                    p["row"]
                    for p in publication["placements"]
                    if (p["row"]["reference_id"], p["row"]["map_id"]) == (ref, world)
                ]
                self.assertEqual(len(sources), count)
                self.assertEqual(visuals[ref], visual)
                for source in sources:
                    before = deepcopy(source)
                    self.assertEqual(source["direction"], signed)
                    row = dict(source, _quest_publication=(publication,))
                    opcode, body = npc_world.spawn(row)
                    self.assertEqual(opcode, 12608)
                    name_length = struct.unpack_from(">H", body, 31)[0]
                    self.assertEqual(
                        struct.unpack_from(">hiihqB", body, 33 + name_length),
                        (ref, source["x"], source["y"], source["z"], world, facing),
                    )
                    self.assertEqual(source, before)
                    self.assertEqual(row["direction"], signed)
