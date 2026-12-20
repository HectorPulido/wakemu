"""The ice fragment starts quest 1217 on USE, so it must drop beforehand."""

from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import combat_drops, frigost_rum, native_quest_complex_loot as loot
from wakfu_server.achievements.item_event_missions import BINDINGS


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.execute.side_effect = self.execute
        self.level = 105
        self.lookups = 0
        self.definition = dict(
            native_class="aJM",
            d=1217,
            aqb=False,
            cjI="GetRealLevel() >= 105",
            cjJ=[{"d": 2178}],
        )
        self.snapshot = dict(running=[], completed=[], active=[], objectives=[])
        self.originals = [{"id": -ref, "ref": ref} for ref in range(2344, 2348)]
        self.group = dict(
            map_id=507,
            group_id=10,
            revision=3,
            team=0,
            account_id=55,
            members=self.originals,
            snapshot=self.snapshot,
        )
        actors = {29: SimpleNamespace(controlled=True, owner_id=55, team=0)}
        for monster in self.originals:
            actors[monster["id"]] = SimpleNamespace(controlled=False, team=1, hp=0)
        self.fight = SimpleNamespace(
            id=113,
            phase="finished",
            winner=0,
            actors=actors,
            events=[{"kind": "death", "actor_id": m["id"]} for m in self.originals],
        )

    def execute(self, query, parameters):
        if "combat_groups" in query:
            self.assertEqual(parameters[:2], (29, 113))
            result = self.group
        else:
            self.assertIn("native_quest_metadata_definitions", query)
            self.assertIn("c.level>=%s", query)
            revision = BINDINGS[("bHS", 3614, 15985, 15986)]["revision"]
            self.assertEqual(parameters, (1217, revision, 29, 55, 105))
            self.lookups += 1
            result = dict(definition=self.definition) if self.level >= 105 else None
        return Mock(fetchone=Mock(return_value=result))

    def permission(self):
        return loot.public_group_permission(
            self.db, 113, 29, fight=self.fight, original_monsters=self.originals
        )

    def test_before_use_real_native_attempts_keep_the_five_percent_boundary(self):
        permission = self.permission()
        self.assertIsNotNone(permission)
        self.assertEqual(self.lookups, 1)
        self.assertEqual(
            [(r["monster_reference"], r["item_reference"]) for r in permission["rows"]],
            [(r, 15985) for r in range(2344, 2348)],
        )
        # 2**53 is not divisible by 20. Straddle the exact 5% threshold.
        for offset, expected in ((0, True), (1, False)):
            planned = combat_drops.plan_player_drops(
                monsters=[
                    dict(actor_id=m["id"], reference=m["ref"]) for m in self.originals
                ],
                character_id=29,
                prospecting_bonus=0,
                can_loot=True,
                fight_context={"quest_complex_loot": permission},
                rng=lambda upper: (
                    upper // 20 + offset
                    if upper == combat_drops.DRAW_DENOMINATOR
                    else 0
                ),
            )
            drops = [d for d in planned if d.item_reference == 15985]
            self.assertEqual(len(drops), 4)
            for drop in drops:
                self.assertEqual(drop.base_probability, Decimal("0.05"))
                self.assertEqual(drop.roll_count, 1)
                self.assertEqual(drop.success, expected)
                self.assertEqual(drop.quantity, 1 if expected else None)
        self.assertEqual(
            self.snapshot, dict(running=[], completed=[], active=[], objectives=[])
        )

    def test_eligibility_is_personal_and_separate_from_the_rum_quest(self):
        self.level = 104
        self.assertIsNone(self.permission())
        self.level = 105
        for changed in (dict(active=[1217], running=[1217]), dict(completed=[1217])):
            with patch.dict(self.snapshot, changed):
                self.assertIsNone(self.permission())
        with patch.dict(self.definition, cjI=""):
            self.assertIsNone(self.permission())
        with patch.dict(self.group, map_id=525):
            self.assertIsNone(self.permission())
        with patch.object(self.fight, "events", self.fight.events[:-1]):
            self.assertIsNone(self.permission())
        with patch.object(self.fight.actors[29], "owner_id", 88):
            self.assertIsNone(self.permission())
        with patch.object(frigost_rum, "validate_distillery"):
            self.snapshot.update(active=[1186], running=[1186])
            self.assertEqual(
                {r["item_reference"] for r in self.permission()["rows"]}, {15853, 15985}
            )
            self.snapshot["completed"] = [1217]
            self.assertEqual(
                {r["item_reference"] for r in self.permission()["rows"]}, {15853}
            )

    def test_changed_native_roll_or_unreviewed_producer_is_rejected(self):
        contract = next(
            row for row in loot.contracts() if row["item_reference"] == 15985
        )
        rows = combat_drops.native_drop_catalog()["monsters"][
            contract["monster_reference"]
        ]
        native = next(row for row in rows if row["reference_id"] == 15985)
        with self.assertRaisesRegex(ValueError, "exact native row"):
            loot.validate_native(contract, [dict(native, probability=1.0)])
        for changed in (
            dict(map_id=525),
            dict(monster_reference=2422),
            dict(quest_id=1186),
        ):
            with self.assertRaisesRegex(ValueError, "discovery scope"):
                loot.validate_native(dict(contract, **changed), [native])
