"""Native stele packet, rotation and cumulative selection contracts."""

import json
from pathlib import Path
import re
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import dungeon_stele
from wakfu_server.wire import proto_fields


class DungeonSteleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sql = (
            Path(__file__).resolve().parents[1]
            / "migrations/133_native_dungeon_steles.sql"
        ).read_text()
        cls.configurations = [
            json.loads(s.replace("''", "'"))
            for s in re.findall(
                r"INSERT INTO dungeon_stele_definitions VALUES \(\d+,'(.*?)'::jsonb\);",
                sql,
            )
        ]

    def test_installed_placements_use_complete_fixed_rotation_definitions(self):
        self.assertEqual(len(self.configurations), 35)
        for config in self.configurations:
            self.assertEqual(len(config["source_sha256"]), 64)
            for tier in config["tiers"]:
                self.assertLessEqual(
                    len(tier["dynamic_rewards"]), tier["dynamic_rewards_count"]
                )
            self.assertTrue(
                all(
                    d["state_id"] > 0 and d["weight"] > 0
                    for d in config["difficulties"]
                )
            )

    def test_rejected_browse_cancels_only_native_stele_occupation(self):
        self.assertEqual(
            dungeon_stele.cancel_packet(99), (12088, struct.pack(">BhqI", 3, 34, 99, 0))
        )
        for invalid in (True, 0, -1):
            with self.assertRaises(ValueError):
                dungeon_stele.cancel_packet(invalid)

    def test_native_request_has_definition_then_difficulties_then_rewards(self):
        body = struct.pack(">qhii hii", 6, 2, 12, 11, 2, 60, 61)
        self.assertEqual(dungeon_stele.request(body), (6, [11, 12], [60, 61]))
        for malformed in (
            body[:-1],
            body + b"\0",
            struct.pack(">qh", 6, -1),
            struct.pack(">qhii h", 6, 2, 11, 11, 0),
        ):
            with self.assertRaises(ValueError):
                dungeon_stele.request(malformed)

    def test_locked_or_unrotated_rewards_cannot_be_selected(self):
        config = self.configurations[0]
        tier = config["tiers"][0]
        reward = tier["dynamic_rewards"][0]["id"]
        with self.assertRaises(ValueError):
            dungeon_stele.plan(config, [], [reward])
        with self.assertRaises(ValueError):
            dungeon_stele.plan(config, [config["difficulties"][0]["id"]], [2**30])
        with self.assertRaises(ValueError):
            dungeon_stele.plan(config, [2**30], [])

    def test_every_tier_publishes_only_current_selected_dynamic_items(self):
        for config in self.configurations:
            difficulties = [r["id"] for r in config["difficulties"]]
            rewards = sorted(
                {r["id"] for t in config["tiers"] for r in t["dynamic_rewards"]}
            )
            chosen = dungeon_stele.plan(config, difficulties, rewards)
            self.assertEqual(
                chosen["item_references"],
                sorted({r["item_reference"] for r in chosen["rewards"]}),
            )
            opcode, body = dungeon_stele.information(config, chosen)
            self.assertEqual(opcode, 13326)
            fields = list(proto_fields(body))
            self.assertEqual(fields[0], (8, config["id"]))
            self.assertEqual([v for t, v in fields if t == 24], sorted(difficulties))
            self.assertEqual(fields[-1], (32, 1))
            self.assertEqual(
                len([1 for t, _ in fields if t == 18]), len(config["tiers"])
            )

    def test_free_option_threshold_uses_native_tier_weight(self):
        config = self.configurations[0]
        chosen = dungeon_stele.plan(
            config, [r["id"] for r in config["difficulties"]], []
        )
        self.assertEqual(chosen["paid_options"], 0)
        self.assertTrue(chosen["rewards"])
        self.assertEqual(
            chosen["state_ids"],
            [
                r["state_id"]
                for r in sorted(config["difficulties"], key=lambda r: r["id"])
            ],
        )

    def test_browsed_tiers_offer_free_choices_without_unlocking_later_rewards(self):
        def options(config, selection=None):
            opcode, body = dungeon_stele.information(config, selection)
            self.assertEqual(opcode, 13326)
            tiers = {}
            for tag, value in proto_fields(body):
                if tag != 18:
                    continue
                fields = list(proto_fields(value))
                tier_id = dict(fields)[8]
                tiers[tier_id] = [
                    dict(proto_fields(reward)) for key, reward in fields if key == 26
                ]
            return tiers

        self.assertEqual(len(self.configurations), 35)
        for config in self.configurations:
            with self.subTest(stele=config["id"]):
                choices = options(config)
                free = []
                for tier in config["tiers"]:
                    rows = choices[tier["id"]]
                    count = tier["free_rewards_count"]
                    self.assertGreaterEqual(len(rows), count)
                    self.assertLessEqual(len(rows), tier["dynamic_rewards_count"])
                    self.assertTrue(all(row[32] == 0 for row in rows))
                    free.extend(row[8] for row in rows[:count])
                difficulties = [row["id"] for row in config["difficulties"]]
                plan = dungeon_stele.plan(config, difficulties, free)
                self.assertEqual(plan["paid_options"], 0)
                self.assertEqual(plan["reward_ids"], sorted(free))
                self.assertCountEqual(
                    [
                        row[8]
                        for rows in options(config, plan).values()
                        for row in rows
                        if row[32]
                    ],
                    free,
                )

        # In D104 the first two tiers each provide one free pick.
        config = next(c for c in self.configurations if c["id"] == 22)
        chosen = dungeon_stele.plan(config, [69, 70], [330, 331])
        self.assertEqual(chosen["paid_options"], 0)
        selected = options(config, chosen)
        self.assertIn({8: 330, 16: 19791, 24: 3, 32: 1}, selected[73])
        self.assertIn({8: 331, 16: 19785, 24: 3, 32: 1}, selected[74])
        with self.assertRaises(ValueError):
            dungeon_stele.plan(config, [69], [331])
        with self.assertRaises(ValueError):
            dungeon_stele.plan(config, [69, 70], [selected[75][0][8]])
        same_tier = dungeon_stele.plan(config, [69, 70], [327, 330])
        self.assertEqual(same_tier["paid_options"], 1)


class DungeonSteleUnscaledEncounterTests(unittest.TestCase):
    def freeze(self, *, scaling=None, selected=None, frozen=None):
        db = Mock()
        # Relation, active run, prior stele snapshot, bound room, selection,
        # frozen difficulty, optional unscaled-run selection check.
        rows = [
            {"relation": "dungeon_stele_encounters"},
            {"status": "active", "current_room": 1, "rooms": [1]},
            {"relation": "dungeon_stele_encounters"},
            None,
            {"status": "active", "room_order": 1},
            frozen,
            selected,
        ]
        db.execute.side_effect = [Mock(fetchone=Mock(return_value=row)) for row in rows]
        with patch(
            "wakfu_server.dungeon_difficulty.selection", return_value={"revision": 1}
        ), patch(
            "wakfu_server.dungeon_difficulty.encounter_scaling", return_value=scaling
        ):
            result = dungeon_stele.freeze_encounter(db, 123, 456)
        return result, db

    def test_unscaled_room_without_steles_has_no_reward_receipt(self):
        result, db = self.freeze()
        self.assertIsNone(result)
        self.assertFalse(
            any("INSERT" in call.args[0] for call in db.execute.call_args_list)
        )

    def test_missing_stasis_receipt_still_rejects_scaled_room(self):
        with self.assertRaisesRegex(ValueError, "Stele profile differs"):
            self.freeze(scaling={"selection_revision": 1})

    def test_unscaled_room_cannot_publish_previously_selected_steles(self):
        with self.assertRaisesRegex(ValueError, "Stele profile differs"):
            self.freeze(selected={"exists": 1})

    def test_frozen_revision_mismatch_still_rejects(self):
        with self.assertRaisesRegex(ValueError, "Stele profile differs"):
            self.freeze(frozen={"snapshot": {"selection_revision": 2}})


if __name__ == "__main__":
    unittest.main()
